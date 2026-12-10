"""Typed, replayable facts constrained by the starter EvidenceStore contract."""
import hashlib
import json
import math
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
PACK = DATA / 'synthetic-dataset'
SCHEMA = Draft202012Validator(json.loads((ROOT / 'contracts/evidence-store.schema.json').read_text()))
CLAUSE_HASHES = {  # Normalized bodies of the clauses implemented by this ruleset.
    'C-01': '38c11f9325ee2fe44803ab7f60c59efafa3c84637c8d6575d6d1160b83067732',
    'C-02': '04c9b91fc903ff835e3cc82f3129673d20b19a6b115d3e2a9728423f8c1d0dec',
    'C-03': 'a8b15808bf3050d43d9df4faf96761be59d0c3f4f73bb6edb1551f691f301937',
    'C-04': '7734a7d0338a5a8b09ab4acf87f30b791f793e6ac548da56f83fbad0f2794941',
    'C-05': '3b6099323cee9374a04c6582846aab47d714b4b6b39a1f899883b70e86237fdb',
}


class ClaimError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def read_text(path, limit=2_000_000):
    if not path.is_file():
        raise ValueError('Missing or non-regular file')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('File exceeds the ingestion size limit')
    return raw.decode('utf-8-sig')


def read_json(path):
    def unique_keys(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError('Duplicate JSON key')
        return obj

    def finite(value):
        raise ValueError(f'Invalid JSON number {value}')

    return json.loads(read_text(path), object_pairs_hook=unique_keys, parse_constant=finite)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def iso_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def money(value):
    return (type(value) in (int, float) and 0 <= value <= 1_000_000_000
            and Decimal(str(value)) * 100 == int(Decimal(str(value)) * 100))


def supported_clause(key, body):
    digest = hashlib.sha256(' '.join(body.split()).encode()).hexdigest()
    return CLAUSE_HASHES.get(key) == digest


def fact(key, source, ref, statement, **attrs):
    return dict(evidence_id=key, source_type=source, source_ref=ref, claim=statement,
                confidence=1.0, attributes=attrs)


def clause_key(clause):
    return 'ev-clause-' + clause.lower()


def valid_attributes(row):
    """Check the typed facts consumed by the blind arbiter beyond the shared schema."""
    key, src, a = row['evidence_id'], row['source_type'], row.get('attributes', {})
    if key == 'ev-form':
        return (src == 'form' and a.get('event') in ('collision', 'mechanical_failure', 'other')
                and type(a.get('described')) is bool and type(a.get('event_conflict')) is bool
                and a.get('zone') in (None, 'left', 'right', 'front', 'rear')
                and (a.get('date') is None or iso_date(a['date']))
                and (a.get('amount_eur') is None or money(a['amount_eur']))
                and (a.get('policy_id') is None or nonempty(a['policy_id']))
                and {'date', 'amount_eur', 'policy_id', 'zone'} <= a.keys())
    if key == 'ev-policy':
        return (src == 'contract' and nonempty(a.get('policy_id')) and money(a.get('deductible_eur'))
                and isinstance(a.get('coverage'), list) and all(map(nonempty, a['coverage']))
                and iso_date(a.get('start')) and iso_date(a.get('end')) and a['start'] <= a['end'])
    if key.startswith('ev-clause-'):
        code = a.get('clause_id')
        return (src == 'contract' and isinstance(code, str) and key == clause_key(code)
                and supported_clause(code, row['claim']))
    if re.fullmatch(r'ev-estimate-\d+', key):
        return src == 'pdf' and money(a.get('amount_eur')) and iso_date(a.get('date'))
    if re.fullmatch(r'ev-image-\d+', key):
        return (src == 'image' and a.get('damage') in ('marked', 'clear')
                and a.get('zone') in ('left', 'right', 'front', 'rear', 'unknown'))
    if re.fullmatch(r'ev-issue-\d+', key):
        return a.get('code') in ('invalid_input', 'low_quality', 'extraction_failed', 'unsupported_contract')
    return False


def validate_store(store):
    error = next(SCHEMA.iter_errors(store), None)
    if error:
        raise ClaimError('invalid_output', f'EvidenceStore schema violation at {error.json_path}')
    seen = set()
    for row in store['evidences']:
        key = row['evidence_id']
        if (key in seen or not nonempty(row.get('source_ref')) or not nonempty(row['claim'])
                or not math.isfinite(row['confidence']) or not valid_attributes(row)):
            raise ClaimError('invalid_output', f'Invalid or duplicate fact {key}')
        seen.add(key)
    if not nonempty(store['claim_id']) or 'ev-form' not in seen or not math.isfinite(store['fraud']['score']):
        raise ClaimError('invalid_output', 'Missing claim identity, form, or finite score')
