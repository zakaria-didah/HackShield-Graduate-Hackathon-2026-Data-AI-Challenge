import contextlib
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from vericlaim.__main__ import main, process
from vericlaim.evidence import DATA, PACK, ClaimError, read_json, validate_store
from vericlaim.intake import DEFAULT_CONTRACT
from vericlaim.rules import decide, seal, verify


class ClaimPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.manifest = self.base / 'claim.json'
        self.claim = read_json(PACK / 'claims.json')[0]
        self.claim['claim_id'] = 'TEST'
        files = [Path(p).name for p in self.claim['attachments']]
        for name in files:
            shutil.copy(DATA / 'sample-claim' / name, self.base / name)
        self.claim['attachments'] = files

    def run_case(self, **sources):
        self.manifest.write_text(json.dumps(self.claim))
        return process(self.manifest, **sources)

    def test_supplied_cases(self):
        for label in read_json(PACK / 'expected-results.json'):
            with self.subTest(case=label['claim_id']):
                bundle = process(PACK / 'claims.json', label['claim_id'])
                store, d = bundle['evidence_store'], bundle['decision']
                validate_store(store)
                verify(store, d)
                self.assertEqual((d['decision'], d['route'], d['fraud_risk']),
                                 (label['coverage_decision'], label['route'], label['fraud_risk']))
                self.assertTrue(set(label['required_citations']) <= set(d['clauses']))
                facts = {f['evidence_id']: f for f in store['evidences']}
                for k in d['citations']:
                    self.assertTrue(facts[k]['source_ref'])
                for signal in d['fraud_signals']:
                    self.assertIn('ev-form', signal['evidence_ids'])
                    self.assertTrue(any(k.startswith('ev-estimate') for k in signal['evidence_ids']))
                self.assertEqual(d['fraud_score'], round(sum(s['weight'] for s in d['fraud_signals']), 2))

    def test_deductible_floor_and_decimal(self):
        for amount, expected in [('299.99', 0), ('375.29', 75.29)]:
            with self.subTest(amount=amount):
                (self.base / 'repair-estimate.txt').write_text(
                    f'Montant total TTC: {amount} EUR\nDate du devis: 2026-11-18')
                self.claim['estimated_amount_eur'] = float(amount)
                self.assertEqual(self.run_case()['decision']['eligible_amount_eur'], expected)

    def test_policy_boundaries(self):
        self.claim['incident']['date'] = '2026-01-01'
        self.assertEqual(self.run_case()['decision']['decision'], 'covered')
        self.claim['incident']['date'] = '2025-12-31'
        self.assertEqual(self.run_case()['decision']['decision'], 'not_covered')

    def test_sample_inline_policy_has_no_verified_term(self):
        bundle = process(DATA / 'sample-claim')
        self.assertEqual(bundle['decision']['route'], 'human_review')
        self.assertEqual(sum(f['source_type'] == 'image' for f in bundle['evidence_store']['evidences']), 3)

    def test_missing_file_does_not_increase_risk(self):
        (self.base / 'repair-estimate.txt').unlink()
        d = self.run_case()['decision']
        self.assertEqual((d['route'], d['fraud_risk'], d['fraud_score']), ('human_review', 'unknown', 0))
        self.assertIn('ev-issue-1', d['citations'])

    def test_corrupt_estimate_and_unreadable_image(self):
        for name, content in [('repair-estimate.txt', b'Montant total TTC: unreadable'),
                              ('damage-left-side.svg', b'\xff')]:
            with self.subTest(name=name):
                p = self.base / name
                original = p.read_bytes()
                p.write_bytes(content)
                self.assertEqual(self.run_case()['decision']['route'], 'human_review')
                p.write_bytes(original)

    def test_unannotated_image_uses_content(self):
        p = self.base / 'damage-left-side.svg'
        p.write_text('<svg xmlns="http://www.w3.org/2000/svg"><title>Vehicle</title></svg>')
        b = self.run_case()
        self.assertIn('low_quality', [f['attributes'].get('code') for f in b['evidence_store']['evidences']])
        self.assertEqual(b['decision']['route'], 'human_review')

    def test_missing_unknown_or_reworded_clause(self):
        old = DEFAULT_CONTRACT.read_text()
        for modified in [old.split('## Clause C-05')[0], old.replace('is covered', 'is excluded')]:
            with self.subTest():
                path = self.base / 'terms.md'
                path.write_text(modified)
                d = self.run_case(contract=path)['decision']
                self.assertEqual(d['route'], 'human_review')
                self.assertIsNone(d['eligible_amount_eur'])

    def test_conflicting_estimates(self):
        (self.base / 'new.txt').write_text('Montant total TTC: 1860 EUR\nDate du devis: 2026-11-18')
        self.claim['attachments'].append('new.txt')
        self.assertEqual(self.run_case()['decision']['route'], 'human_review')

    def test_opposite_side_routes_for_clarification(self):
        self.claim['incident']['description'] = 'Right side collision while reversing.'
        d = self.run_case()['decision']
        self.assertEqual(d['route'], 'human_review')
        self.assertEqual(d['fraud_signals'][0]['code'], 'damage_side_conflict')

    def test_bad_fields(self):
        for key, value in [('estimated_amount_eur', True), ('incident', None),
                           ('attachments', 'not a list'), ('policy_id', ['invalid'])]:
            with self.subTest(key=key):
                original = self.claim[key]
                self.claim[key] = value
                self.assertEqual(self.run_case()['decision']['route'], 'human_review')
                self.claim[key] = original

    def test_attachment_root_and_unknown_format(self):
        for name in ['../outside.txt', '/absolute/path.svg', 'random.png']:
            with self.subTest(name=name):
                self.claim['attachments'] = [name]
                b = self.run_case()
                self.assertEqual(b['decision']['route'], 'human_review')
                self.assertEqual(b['decision']['fraud_signals'], [])

    def test_duplicate_policy_is_unresolved(self):
        path = self.base / 'policies.json'
        policies = read_json(PACK / 'policies.json')
        path.write_text(json.dumps(policies + policies))
        self.assertEqual(self.run_case(policies=path)['decision']['route'], 'human_review')

    def test_replay_after_removing_all_claim_inputs(self):
        b = self.run_case()
        for p in self.base.iterdir():
            p.unlink()
        self.assertEqual(decide(json.loads(json.dumps(b['evidence_store']))), b['decision'])

    def test_schema_or_audit_tampering_is_rejected(self):
        for mode in ['missing', 'duplicate', 'score', 'clause', 'amount']:
            with self.subTest(mode=mode):
                store = self.run_case()['evidence_store']
                if mode == 'missing':
                    del store['domain']
                elif mode == 'duplicate':
                    store['evidences'].append(store['evidences'][0])
                elif mode == 'score':
                    store['fraud']['score'] = 0.9
                elif mode == 'clause':
                    next(r for r in store['evidences'] if r['evidence_id'] == 'ev-clause-c-01')['claim'] = 'Altered'
                else:
                    store['evidences'][0]['attributes']['amount_eur'] = 'NaN'
                with self.assertRaises(ClaimError):
                    decide(store)

    def test_wrong_citation_and_wrong_conclusion(self):
        b = self.run_case()
        for target, expected_code in [('citation', 'citation_invalid'), ('payout', 'invalid_output'),
                                      ('unrelated', 'invalid_output')]:
            with self.subTest(target=target):
                d = copy.deepcopy(b['decision'])
                if target == 'citation':
                    d['reasons'][0]['evidence_ids'].append('ev-invented')
                elif target == 'payout':
                    d['eligible_amount_eur'] = 2000
                else:
                    d['reasons'][1]['evidence_ids'] = ['ev-image-0']
                with self.assertRaises(ClaimError) as err:
                    verify(b['evidence_store'], d)
                self.assertEqual(err.exception.code, expected_code)

    def test_low_confidence_or_conflicting_form_blocks_payment(self):
        store = self.run_case()['evidence_store']
        store['evidences'][0]['confidence'] = 0.6
        self.assertEqual(decide(seal(store))['route'], 'human_review')
        self.claim['incident']['estimated_amount_eur'] = 3800
        self.assertIsNone(self.run_case()['decision']['eligible_amount_eur'])

    def test_additional_breakdown_terms_block_automatic_exclusion(self):
        self.claim['incident'].update(type='mechanical_failure', description='Engine failure without a collision.')
        registry = read_json(PACK / 'policies.json')
        registry[0]['coverage'].append('extended_warranty')
        path = self.base / 'registry.json'
        path.write_text(json.dumps(registry))
        self.assertEqual(self.run_case(policies=path)['decision']['route'], 'human_review')

    def test_cli_rejection_and_atomic_output(self):
        self.run_case()
        output = self.base / 'result.json'
        bad = self.base / 'bad.json'
        bad.write_text('{"claim_id": "one", "claim_id": "two"}')
        errors, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(out):
            self.assertEqual(main(['process', str(self.manifest), '--output', str(output)]), 0)
            original = output.read_bytes()
            self.assertEqual(main(['process', str(bad), '--output', str(output)]), 2)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(main(['replay', str(output)]), 0)
        self.assertEqual(json.loads(errors.getvalue())['error'], 'invalid_input')
        self.assertEqual(json.loads(out.getvalue())['eligible_amount_eur'], 1550)


if __name__ == '__main__':
    unittest.main()
