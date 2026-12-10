"""Reproduce development-set and stress-case metrics against separately stored labels."""
import argparse
import math
import platform
import shutil
import statistics
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from vericlaim.__main__ import emit, process
from vericlaim.evidence import DATA, PACK, ROOT, read_json
from vericlaim.rules import FRAUD_THRESHOLD

# Independent transcriptions of field values visible in the supplied source documents.
REFERENCE_FIELDS = {
    'CLM-SYN-001': ('2026-11-17', 1850, 300, 'marked', 'left', 1850, '2026-11-18'),
    'CLM-SYN-002': ('2026-11-20', 4200, 500, 'clear', 'front', None, None),
    'CLM-SYN-003': ('2026-11-25', 9800, 750, 'marked', 'left', 1850, '2026-11-18'),
    'CLM-SYN-004': ('2026-11-28', 3100, 0, None, None, 1850, '2026-11-18'),
}


def ratio(a, b):
    return round(a / b, 4) if b else None


def metrics(rows):
    n = len(rows)
    cm = Counter()
    for row in rows:
        actual = row['route'] == 'fraud_review'
        target = row['expected_route'] == 'fraud_review'
        cm['tp' if target and actual else 'fn' if target else 'fp' if actual else 'tn'] += 1
    tp, fp, fn = (cm[key] for key in ('tp', 'fp', 'fn'))
    automatic = [r for r in rows if r['route'] == 'automatic']
    review = [r for r in rows if r['route'] != 'automatic']
    return dict(
        cases=n, decision_accuracy=ratio(sum(r['decision'] == r['expected_decision'] for r in rows), n),
        route_accuracy=ratio(sum(r['route'] == r['expected_route'] for r in rows), n),
        human_review_rate=ratio(len(review), n),
        automatic_precision=ratio(sum(r['expected_route'] == 'automatic' and
                                      r['expected_decision'] == r['decision'] for r in automatic), len(automatic)),
        review_precision=ratio(sum(r['expected_route'] != 'automatic' for r in review), len(review)),
        fraud_review_confusion={k: cm[k] for k in ('tp', 'fp', 'fn', 'tn')},
        fraud_review_precision=ratio(tp, tp + fp), fraud_review_recall=ratio(tp, tp + fn),
        fraud_review_f1=ratio(2 * tp, 2 * tp + fp + fn),
        citation_resolution=ratio(sum(r['citations_found'] for r in rows), sum(r['citations'] for r in rows)),
        decisions_without_valid_citations=sum(not r['citations'] or r['citations'] != r['citations_found'] for r in rows),
    )


def record(bundle, target, route):
    d, store = bundle['decision'], bundle['evidence_store']
    ids = {f['evidence_id'] for f in store['evidences']}
    return dict(claim_id=d['claim_id'], expected_decision=target, decision=d['decision'],
                expected_route=route, route=d['route'], score=d['fraud_score'], risk=d['fraud_risk'],
                payout_eur=d['eligible_amount_eur'], clauses=d['clauses'], citations=len(d['citations']),
                citations_found=sum(k in ids for k in d['citations']),
                errors=[f['attributes']['code'] for f in store['evidences'] if f['evidence_id'].startswith('ev-issue')])


def benchmark(repeat):
    labels = read_json(PACK / 'expected-results.json')
    manifest = PACK / 'claims.json'
    rows, latencies = [], []
    correct_fields = total_fields = 0
    for label in labels:
        cid = label['claim_id']
        bundle = process(manifest, cid)
        row = record(bundle, label['coverage_decision'], label['route'])
        row['expected_risk'] = label['fraud_risk']
        row['required_clauses'] = label['required_citations']
        rows.append(row)
        facts = {f['evidence_id']: f['attributes'] for f in bundle['evidence_store']['evidences']}
        img = next((v for k, v in facts.items() if k.startswith('ev-image-')), {})
        estimate = next((v for k, v in facts.items() if k.startswith('ev-estimate-')), {})
        values = (facts['ev-form']['date'], facts['ev-form']['amount_eur'], facts['ev-policy']['deductible_eur'],
                  img.get('damage'), img.get('zone'), estimate.get('amount_eur'), estimate.get('date'))
        for observed, expected in zip(values, REFERENCE_FIELDS[cid]):
            if expected is not None:
                total_fields += 1
                correct_fields += observed == expected
    for _ in range(repeat):
        for label in labels:
            start = perf_counter_ns()
            process(manifest, label['claim_id'])
            latencies.append((perf_counter_ns() - start) / 1e6)

    stress = []
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        for case in read_json(ROOT / 'evaluation/scenarios.json'):
            folder = base / case['id']
            folder.mkdir()
            shutil.copy(DATA / 'sample-claim/damage-left-side.svg', folder / 'view.svg')
            if case['quote_date']:
                (folder / 'quote.txt').write_text(
                    f"Montant total TTC: {case['quote']} EUR\nDate du devis: {case['quote_date']}",
                    encoding='utf-8')
            claim = dict(claim_id=case['id'], policy_id='POL-SYN-AUTO-001', estimated_amount_eur=case['declared'],
                         incident=dict(date=case['incident'], type='collision', description=case['description']),
                         attachments=['view.svg', 'quote.txt'])
            emit(claim, folder / 'claim.json')
            b = process(folder)
            row = record(b, case['decision'], case['route'])
            row.update(expected_payout_eur=case['payout'], reference=case['reference'])
            stress.append(row)
    supplied_metrics = metrics(rows)
    supplied_metrics.update(field_exact_match={'correct': correct_fields, 'evaluated': total_fields},
                            risk_band_matches=sum(r['risk'] == r['expected_risk'] for r in rows),
                            required_clause_matches=sum(set(r['required_clauses']) <= set(r['clauses']) for r in rows))
    return dict(supplied={'metrics': supplied_metrics, 'cases': rows},
                stress={'metrics': metrics(stress), 'cases': stress},
                timing={'python': platform.python_version(), 'platform': f'{platform.system()} {platform.machine()}',
                        'runs_per_supplied_case': repeat, 'observations': len(latencies),
                        'mean_ms': round(statistics.mean(latencies), 3),
                        'p95_ms': round(sorted(latencies)[math.ceil(len(latencies) * 0.95) - 1], 3)},
                external_service_cost_eur_per_claim=0, fraud_review_threshold=FRAUD_THRESHOLD)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeat', type=int, default=50)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be positive')
    report = benchmark(args.repeat)
    emit(report, args.output)
    m = report['supplied']['metrics']
    return 0 if (m['route_accuracy'] == m['decision_accuracy'] == m['citation_resolution'] == 1
                 and m['required_clause_matches'] == m['risk_band_matches'] == m['cases']) else 1


if __name__ == '__main__':
    sys.exit(main())
