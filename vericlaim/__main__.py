"""Command-line entry points for intake, demonstration, and offline evidence replay."""
import argparse
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .evidence import PACK, ClaimError, read_json
from .intake import DEFAULT_CONTRACT, collect
from .rules import decide, seal, verify


def process(manifest, claim_id=None, **sources):
    store = seal(collect(manifest, claim_id, **sources))
    decision = decide(store)
    return {'evidence_store': store, 'decision': decision}


def emit(value, path=None):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    if path is None:
        print(payload, end='')
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.close()
            tmp_path.replace(path)
        finally:
            tmp_path.unlink(missing_ok=True)


def demo():
    for row in read_json(PACK / 'claims.json'):
        bundle = process(PACK / 'claims.json', row['claim_id'])
        d = bundle['decision']
        print(f"\n{d['claim_id']}  {d['decision']} / {d['route']}  |  risk {d['fraud_score']:.2f} ({d['fraud_risk']})")
        refs = {r['evidence_id']: r['source_ref'] for r in bundle['evidence_store']['evidences']}
        for item in d['reasons']:
            print(' ', item['text'])
            print('   ', ', '.join(f'{k} [{refs[k]}]' for k in item['evidence_ids']))
        for item in d['fraud_signals']:
            print(f"  +{item['weight']:.2f}  {item['code']}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog='vericlaim', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('process', help='Process one claim and emit a JSON decision bundle')
    run.add_argument('manifest', type=Path, help='Claim JSON file, batch JSON, or directory with claim.json')
    run.add_argument('--claim-id', help='Record identifier for batch JSON')
    run.add_argument('--policies', type=Path, default=PACK / 'policies.json')
    run.add_argument('--contract', type=Path, default=DEFAULT_CONTRACT)
    run.add_argument('--attachment-root', type=Path, help='Allowed root for relative attachment references')
    run.add_argument('--output', type=Path, help='Write JSON atomically to this path')
    replay = commands.add_parser('replay', help='Verify a saved decision or adjudicate a standalone EvidenceStore')
    replay.add_argument('artifact', type=Path)
    commands.add_parser('demo', help='Show the four synthetic decisions, evidence references, and scores')
    args = parser.parse_args(argv)
    try:
        if args.command == 'demo':
            demo()
        elif args.command == 'process':
            bundle = process(args.manifest, args.claim_id, policies=args.policies,
                             contract=args.contract, attachment_root=args.attachment_root)
            if args.output and args.output.resolve() in {
                args.manifest.resolve(), (args.manifest / 'claim.json').resolve(),
                args.policies.resolve(), args.contract.resolve()
            }:
                raise ClaimError('invalid_input', 'Output path would overwrite an input.')
            emit(bundle, args.output)
        else:
            saved = read_json(args.artifact)
            if isinstance(saved, dict) and 'evidence_store' in saved:
                verify(saved['evidence_store'], saved.get('decision'))
                emit(saved['decision'])
            else:
                emit(decide(saved))
        return 0
    except (ValueError, OSError, RecursionError) as exc:
        code = getattr(exc, 'code', 'invalid_input')
        print(json.dumps({'status': 'rejected', 'error': code, 'message': str(exc)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
