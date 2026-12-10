"""Resolve one claim and collect auditable facts before adjudication."""
import re
from datetime import datetime
from pathlib import Path

from .documents import attachment_fact, contract_facts, normalize, zone
from .evidence import (DATA, PACK, ClaimError, fact, iso_date, money, nonempty,
                       read_json, valid_attributes)

DEFAULT_CONTRACT = PACK / 'contracts/auto-policy-synthetic.md'


def select_claim(path, claim_id):
    records = read_json(path)
    if isinstance(records, list):
        if not claim_id:
            raise ClaimError('invalid_input', 'Select one batch record with --claim-id')
        matches = [(row, f'{path.name}#/{i}') for i, row in enumerate(records)
                   if isinstance(row, dict) and row.get('claim_id') == claim_id]
    else:
        matches = [(records, path.name + '#')] if isinstance(records, dict) else []
    if len(matches) != 1:
        raise ClaimError('invalid_input', 'Expected exactly one matching claim object')
    row, ref = matches[0]
    if not nonempty(row.get('claim_id')) or (claim_id and row['claim_id'] != claim_id):
        raise ClaimError('invalid_input', 'Missing or mismatched claim identity')
    if row.get('domain', 'auto') != 'auto':
        raise ClaimError('invalid_input', 'Only automobile claims are supported')
    return row, ref


def interpret_event(incident, description):
    stated = incident.get('type')
    collision = r'\b(collision|crash|choc|impact)\b'
    denies_collision = re.search(r'\b(without|no|sans)\s+(?:(?:an?|insured|any|une?)\s+)*' + collision, description)
    if stated is None and re.search(collision, description) and not denies_collision:
        stated = 'collision'
    if stated == 'collision':
        return stated, bool(denies_collision)
    if stated == 'mechanical_failure':
        # C-02 requires the absence of an insured collision.
        return stated, not bool(denies_collision)
    return 'other', False


def collect(manifest, claim_id=None, *, policies=PACK / 'policies.json', contract=DEFAULT_CONTRACT,
            attachment_root=None):
    path = Path(manifest).resolve()
    if path.is_dir():
        path = path / 'claim.json'
    try:
        raw, ref = select_claim(path, claim_id)
    except (ValueError, OSError, RecursionError) as exc:
        raise ClaimError('invalid_input', str(exc)) from exc
    facts = []
    issue_count = 0

    def issue(src, location, code, message):
        nonlocal issue_count
        issue_count += 1
        facts.append(fact(f'ev-issue-{issue_count}', src, location, message, code=code))

    incident = raw.get('incident')
    if not isinstance(incident, dict):
        incident = {}
        issue('form', ref + '/incident', 'invalid_input', 'Incident must be an object.')
    description = incident.get('description')
    described = nonempty(description)
    description = normalize(description) if described else ''
    event, conflict = interpret_event(incident, description)
    day = incident.get('date')
    if not iso_date(day):
        day = None
        issue('form', ref + '/incident/date', 'invalid_input', 'A valid incident date is required.')
    if 'declared_at' in raw:
        try:
            declared = datetime.fromisoformat(raw['declared_at']).date().isoformat()
            if day and declared < day:
                raise ValueError
        except (TypeError, ValueError):
            issue('form', ref + '/declared_at', 'invalid_input', 'Report timestamp is invalid or predates the incident.')
    amount = raw.get('estimated_amount_eur', incident.get('estimated_amount_eur'))
    if ('estimated_amount_eur' in incident and 'estimated_amount_eur' in raw
            and incident['estimated_amount_eur'] != raw['estimated_amount_eur']):
        issue('form', ref, 'invalid_input', 'The two declared repair amounts disagree.')
    if amount is not None and not money(amount):
        amount = None
        issue('form', ref, 'invalid_input', 'Declared amount is invalid.')
    inline = raw.get('policy', {})
    inline = inline if isinstance(inline, dict) else {}
    policy_id = raw.get('policy_id', inline.get('policy_id'))
    policy_id = policy_id if nonempty(policy_id) else None
    facts.append(fact('ev-form', 'form', ref,
                      f'Declared event {event}, date {day}, estimate EUR {amount}, policy {policy_id}.',
                      event=event, date=day, described=described, policy_id=policy_id,
                      amount_eur=amount, zone=zone(description), event_conflict=conflict))

    try:
        registry = read_json(Path(policies))
        if not isinstance(registry, list):
            raise ValueError('Policy register must be an array.')
        matches = [(i, p) for i, p in enumerate(registry) if isinstance(p, dict) and policy_id
                   and p.get('policy_id') == policy_id]
        if len(matches) != 1:
            raise ValueError('No unique matching policy with independently verifiable effective dates.')
        i, policy = matches[0]
        terms = fact('ev-policy', 'contract', f'{Path(policies).name}#/{i}',
                     f'Registered terms for {policy_id}.', policy_id=policy_id,
                     coverage=policy.get('coverage'), start=policy.get('effective_from'),
                     end=policy.get('effective_to'), deductible_eur=policy.get('deductible_eur'))
        if not valid_attributes(terms):
            raise ValueError('Invalid policy dates, coverage or deductible.')
        facts.append(terms)
        if inline.get('policy_id', policy_id) != policy_id or (
                'deductible_eur' in inline and inline['deductible_eur'] != policy['deductible_eur']):
            issue('form', ref + '/policy', 'invalid_input', 'Declared policy terms disagree with the register.')
    except (ValueError, OSError, RecursionError) as exc:
        issue('contract', Path(policies).name, 'invalid_input', str(exc))

    try:
        facts.extend(contract_facts(Path(contract)))
    except (ValueError, OSError) as exc:
        issue('contract', Path(contract).name, 'unsupported_contract', str(exc))

    root = Path(attachment_root).resolve() if attachment_root else (
        DATA if path.is_relative_to(DATA) else path.parent)
    attachments = raw.get('attachments')
    if not isinstance(attachments, list) or len(attachments) > 32:
        issue('form', ref + '/attachments', 'invalid_input', 'Expected an array of at most 32 attachments.')
        attachments = []
    seen = set()
    for i, entry in enumerate(attachments):
        location = f'{ref}/attachments/{i}'
        name = entry.get('path') if isinstance(entry, dict) else entry
        try:
            if not nonempty(name) or Path(name).is_absolute():
                raise ValueError('Attachment requires a relative path.')
            target = (path.parent / name).resolve()
            if not target.is_relative_to(root):
                raise ValueError('Attachment outside the allowed data directory.')
            src = {'.txt': 'pdf', '.svg': 'image'}.get(target.suffix.lower())
            if not src or isinstance(entry, dict) and entry.get('type', src) != src:
                raise ValueError('Unsupported attachment format or declared type.')
            if target in seen:
                continue
            seen.add(target)
            facts.append(attachment_fact(target, name, i))
        except (ValueError, OSError, RuntimeError) as exc:
            issue('form', location, getattr(exc, 'code', 'invalid_input'), f'{name!r}: {exc}')
    return dict(claim_id=raw['claim_id'], domain='auto', evidences=facts,
                fraud={'score': 0, 'signals': []}, consistency={'status': 'consistent', 'issues': []})
