"""Rules for the supplied synthetic contract. This module receives facts only."""
import json
from decimal import Decimal

from .evidence import ClaimError, clause_key, validate_store

FRAUD_THRESHOLD = 0.65


def reason(text, *ids):
    return {'text': text, 'evidence_ids': list(dict.fromkeys(ids))}


def assess(store):
    validate_store(store)
    rows = {row['evidence_id']: row for row in store['evidences']}
    form = rows['ev-form']['attributes']
    policy = rows.get('ev-policy', {}).get('attributes')
    estimates = {k: v['attributes'] for k, v in rows.items() if k.startswith('ev-estimate-')}
    images = {k: v['attributes'] for k, v in rows.items() if k.startswith('ev-image-')}
    marked = [k for k, v in images.items() if v['damage'] == 'marked']
    gaps = [reason(v['claim'], k) for k, v in rows.items() if k.startswith('ev-issue-')]
    signals = []
    basis = []
    clauses = []

    def apply(code):
        key = clause_key(code)
        if key not in rows:
            gaps.append(reason(f'Applicable clause {code} is unavailable for verification.', 'ev-form'))
            return []
        if code not in clauses:
            clauses.append(code)
        return [key]

    def signal(code, weight, text, *ids):
        signals.append(dict(code=code, weight=weight, **reason(text, 'ev-form', *ids)))

    uncertain = [k for k, row in rows.items() if row['confidence'] < 0.8]
    if uncertain:
        gaps.append(reason('Extracted evidence falls below the 0.80 confidence floor.', *uncertain))
    if not form['described'] or not form['date']:
        gaps.append(reason('The incident needs a description and a valid date.', 'ev-form'))
    if policy is None or policy['policy_id'] != form['policy_id']:
        gaps.append(reason('The declared policy has no matching, validated terms.', 'ev-form'))
        policy = None
    if form['event_conflict']:
        gaps.append(reason('The stated cause and the collision history require clarification.', 'ev-form'))

    decision, payout = 'undetermined', None
    if form['event'] == 'mechanical_failure':
        refs = apply('C-02')
        if not form['event_conflict'] and policy and form['date']:
            if set(policy['coverage']) - {'collision_damage', 'theft', 'glass', 'third_party_liability'}:
                gaps.append(reason('Additional registered coverage requires review of its own contract.', 'ev-policy'))
            else:
                decision = 'not_covered'
                basis.append(reason('The form reports a mechanical failure without a collision. C-02 excludes it from collision cover; the registered policy shows no breakdown cover.',
                                    'ev-form', 'ev-policy', *refs))
    elif form['event'] == 'collision':
        refs = apply('C-01')
        early = [k for k, v in estimates.items() if form['date'] and v['date'] < form['date']]
        if early:
            signal('estimate_predates_incident', 0.45, 'The repair estimate predates the reported collision.', *early)
        different = []
        if form['amount_eur'] is not None:
            declared = Decimal(str(form['amount_eur']))
            for key, estimate in estimates.items():
                quoted = Decimal(str(estimate['amount_eur']))
                if abs(declared - quoted) >= max(Decimal(250), quoted / 4):
                    different.append(key)
        if different:
            signal('amount_discrepancy', 0.35, 'Declared and documented costs differ by at least EUR 250 and 25% of the estimate.', *different)
        known_sides = [k for k in marked if images[k]['zone'] in ('left', 'right')]
        if form['zone'] in ('left', 'right') and known_sides and all(
                images[k]['zone'] != form['zone'] for k in known_sides):
            signal('damage_side_conflict', 0.30, 'Marked damage is on the opposite side to the declaration.', *known_sides)

        if not estimates:
            gaps.append(reason('No readable, dated repair estimate was supplied.', 'ev-form'))
        if not marked:
            gaps.append(reason('No supplied illustration corroborates visible damage.', 'ev-form', *images))
        elif form['zone'] in ('front', 'rear') and all(images[k]['zone'] != form['zone'] for k in marked):
            gaps.append(reason('The marked illustrations do not verify the declared impact location.', 'ev-form', *marked))
        if len({(v['date'], v['amount_eur']) for v in estimates.values()}) > 1:
            gaps.append(reason('Multiple estimates disagree; the eligible amount is unresolved.', *estimates))
        if policy and form['date']:
            in_period = policy['start'] <= form['date'] <= policy['end']
            if not in_period or 'collision_damage' not in policy['coverage']:
                decision = 'not_covered'
                message = ('Incident falls outside the registered policy period.' if not in_period else
                           'The registered policy does not include collision damage.')
                basis.append(reason(message, 'ev-form', 'ev-policy', *refs))
            elif not gaps and not signals and estimates and marked:
                deductible_refs = apply('C-05')
                amount = next(iter(estimates.values()))['amount_eur']
                payout = float(max(0, Decimal(str(amount)) - Decimal(str(policy['deductible_eur']))))
                decision = 'covered'
                basis.append(reason('The dated collision falls within the policy period and the marked damage and estimate support the claim.',
                                    'ev-form', 'ev-policy', *marked, *estimates, *refs))
                basis.append(reason(f"EUR {amount:.2f} less the EUR {policy['deductible_eur']:.2f} deductible gives EUR {payout:.2f} eligible.",
                                    'ev-policy', *estimates, *deductible_refs))
    else:
        gaps.append(reason('The incident type requires a coverage rule outside this ruleset.', 'ev-form'))

    score = min(1.0, round(sum(s['weight'] for s in signals), 2))
    if gaps:
        evidence_refs = apply('C-03')
        if evidence_refs:
            gaps.append(reason('C-03 requires clarification of incomplete evidence.', *evidence_refs))
    if signals:
        fraud_refs = apply('C-04')
        for item in signals:
            item['evidence_ids'].extend(fraud_refs)
    if score >= FRAUD_THRESHOLD:
        route, risk = 'fraud_review', 'high'
    elif gaps or signals or decision == 'undetermined':
        route, risk = 'human_review', 'moderate' if signals else 'unknown'
    else:
        route, risk = 'automatic', 'low'

    if route != 'automatic':
        decision, payout, basis = 'undetermined', None, []
    elif decision == 'not_covered':
        payout = 0.0
    # Every cited applicable clause is attached to a reason, including review context.
    reasons = basis + gaps + [reason(s['text'], *s['evidence_ids']) for s in signals]
    used = {k for item in reasons for k in item['evidence_ids']}
    for code in clauses:
        key = clause_key(code)
        if key not in used:
            reasons.append(reason(f'{code} applies to the declared event.', 'ev-form', key))
    citations = list(dict.fromkeys(k for item in reasons for k in item['evidence_ids']))
    explanation = ' '.join(r['text'] for r in reasons)
    decision_record = dict(claim_id=store['claim_id'], decision=decision, route=route,
                           fraud_score=score, fraud_risk=risk, fraud_signals=signals,
                           eligible_amount_eur=payout, citations=citations, clauses=clauses,
                           confidence=min((rows[k]['confidence'] for k in citations), default=0)
                           if route == 'automatic' else 0.0,
                           needs_human_review=route != 'automatic', reasons=reasons, explanation=explanation)
    fraud = {'score': score, 'signals': [s['code'] for s in signals]}
    consistency = {'status': 'inconsistent' if signals else 'ambiguous' if gaps else 'consistent',
                   'issues': [r['text'] for r in gaps] + [s['text'] for s in signals]}
    return fraud, consistency, decision_record


def seal(store):
    store['fraud'], store['consistency'], _ = assess(store)
    return store


def decide(store):
    fraud, consistency, result = assess(store)
    if fraud != store['fraud'] or consistency != store['consistency']:
        raise ClaimError('invalid_output', 'Audit fields disagree with the evidence.')
    validate_citations(store, result)
    return result


def validate_citations(store, result):
    known = {r['evidence_id'] for r in store['evidences']}
    cited = result.get('citations')
    if not isinstance(cited, list) or not cited or any(not isinstance(k, str) or k not in known for k in cited):
        raise ClaimError('citation_invalid', 'Decision citations must resolve in this EvidenceStore.')
    for item in result['reasons'] + result['fraud_signals']:
        if not item['evidence_ids'] or any(k not in cited for k in item['evidence_ids']):
            raise ClaimError('citation_invalid', 'An explanation has a missing or unresolved citation.')


def verify(store, candidate):
    expected = decide(store)
    if not isinstance(candidate, dict):
        raise ClaimError('invalid_output', 'Expected a decision object.')
    try:
        validate_citations(store, candidate)
    except (TypeError, KeyError) as exc:
        raise ClaimError('invalid_output', 'Malformed decision explanation.') from exc
    # Comparing canonical JSON also distinguishes booleans from numeric scores.
    if json.dumps(candidate, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ClaimError('invalid_output', 'Decision differs from blind evidence replay.')
