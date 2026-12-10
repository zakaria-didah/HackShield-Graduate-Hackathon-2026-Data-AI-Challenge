# VeriClaim · automobile claims triage

VeriClaim reads a synthetic automobile claim, checks it against the registered policy and produces a coverage decision, fraud-risk score and reasons linked to source evidence. The CLI runs locally. The [technical report](report/vericlaim.pdf) contains the architecture, measurements, failure analysis and a fillable registration table.

## Install and run

From the repository root, use Python 3.11 or newer. The only runtime dependency is `jsonschema`. If it is already installed, start with the demo. For a new environment on Linux or macOS, run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m vericlaim demo
```

On Windows, activate the environment with `.venv\Scripts\Activate.ps1`. The demo prints all four decisions, the supporting evidence IDs and source locations, and each fraud signal's contribution. Processing uses local files and requires no API credentials.

## Process, inspect and replay

```sh
python -m vericlaim process data/synthetic-dataset/claims.json \
  --claim-id CLM-SYN-003 --output local-output/claim-003.json
python -m vericlaim replay local-output/claim-003.json
python -m vericlaim process data/sample-claim
```

Omit `--output` to print JSON. Each output bundle contains an `evidence_store` and a `decision`. Each decision reason names evidence IDs. Look these up in `evidences` for the normalized values and the originating JSON record, document fields, SVG annotations or contract lines. For example, case 003 links both its €9,800 declaration and the €1,850 quote to the amount-discrepancy signal. The quote also predates the incident. The two weights, 0.35 and 0.45, give a score of 0.80.

Replay takes a saved bundle or a standalone EvidenceStore. For a bundle it verifies the saved decision against a fresh adjudication. An invalid claim identity, malformed JSON or invalid replay exits with status 2 and a structured rejection on stderr. A degraded but identifiable claim returns a review decision and its extraction issues. The standalone sample has no matching dated policy record and correctly takes this path.

For a new synthetic fixture, supply one JSON object following the shape of a record in [claims.json](data/synthetic-dataset/claims.json). Use `--policies path/to/policies.json` to select its trusted policy register and `--contract path/to/contract.md` for the contract. Relative attachment paths resolve from the manifest directory. By default they must stay in that directory for external fixtures, or within the repository's data directory for supplied fixtures. Use `--attachment-root` for a larger, explicitly selected fixture directory.

## Supplied results

| Claim | Coverage decision | Route | Risk score / band | Eligible EUR | Clauses |
| --- | --- | --- | --- | ---: | --- |
| CLM-SYN-001 | Covered | Automatic | 0.00 / low | 1,550 | C-01, C-05 |
| CLM-SYN-002 | Undetermined | Human review | 0.00 / unknown | Pending | C-01, C-03 |
| CLM-SYN-003 | Undetermined | Fraud review | 0.80 / high | Pending | C-01, C-04 |
| CLM-SYN-004 | Not covered | Automatic | 0.00 / low | 0 | C-02 |

Case 002 lacks a repair estimate and the available front view is annotated as clear. Missing evidence adds zero fraud points. Case 004 declares a mechanical failure without a collision on a liability-only policy. Its collateral bodywork quote does not establish a covered event.

## Tests and measurements

```sh
python -m unittest discover -s tests -v
python -m evaluation --repeat 50 --output local-output/evaluation.json
```

| Metric | Supplied development set | Separate stress scenarios |
| --- | ---: | ---: |
| Coverage decision accuracy | 4/4 | 7/8 |
| Routing accuracy | 4/4 | 6/8 |
| Human-review rate, including specialist review | 2/4 | 4/8 |
| Fraud-review precision / recall / F1 | 1.00 / 1.00 / 1.00 | 0.50 / 0.50 / 0.50 |
| Resolved evidence citations | 17/17 | 37/37 |

The evaluator matched 24/24 transcribed source values on the supplied fixtures. Across 200 warm-process calls on the recorded host, mean latency was 1.714 ms and p95 was 2.712 ms. External service fees were €0 per claim. The timing includes disk reads and arbitration and excludes interpreter startup and JSON serialization. The visible development labels establish regression behavior. The eight authored stress cases reuse synthetic assets. In one, a clerical attachment error triggered specialist review. In another, the system approved a reused illustration whose archive match was unavailable to intake. The fraud metric measures specialist referral and the datasets contain no verified fraud outcomes. [Measured results](results/evaluation.json) · [Stress scenarios and reference labels](evaluation/scenarios.json)

## Implementation

1. **Intake** validates the form, resolves a unique registered policy and confines attachment reads to the selected data directory. Missing files and invalid policy terms become evidence with an error code. [Claim intake](vericlaim/intake.py)
2. **Extraction** parses dates and EUR totals in the starter's UTF-8 text estimate, reads machine-authored SVG captions, and retrieves the contract's Markdown clauses. The starter schema calls estimate evidence `pdf`; the source reference identifies its actual text file. The extractor recognizes the normalized wording of the supplied contract. Changed wording requires review. [Extractors](vericlaim/documents.py)
3. **Evidence validation** applies the supplied JSON Schema plus role, type, uniqueness and provenance checks. [Shared schema](contracts/evidence-store.schema.json) · [Evidence validation](vericlaim/evidence.py)
4. **Arbitration** uses only the validated store. It checks event, period, coverage, damage corroboration and deductible. Collision discrepancies add 0.45 for an early estimate, 0.35 for a gap of at least €250 and 25% of the quoted total, and 0.30 for an opposite-side damage mark. The score is capped at 1. A score of at least 0.65 triggers specialist review. A smaller positive score triggers ordinary review. Unknown evidence, unsupported events and low-confidence facts also require review. [Decision rules and replay validation](vericlaim/rules.py)

`confidence` reports the lowest cited extraction confidence on an automatic decision and zero on an unresolved decision. Template extractions receive 1.0 when validated. It measures successful reading of a supported template. Neither this value nor the fraud score is calibrated against real insurance outcomes.

## Scope and submission files

The implementation uses the supplied synthetic datasets. Image analysis reads SVG annotations. Photographs, scanned PDFs, OCR, real-world fraud prevalence and cross-claim identity matching are outside the measured scope. VehiDE was optional and unused. [Synthetic data inventory](data/synthetic-dataset/README.md) · [VehiDE instructions](data/vehide/README.md)

The submission index includes the PDF, a short demonstration and a replayable example. [Submission](SUBMISSION.md) · [Example decision and evidence](results/example-decision.json) · [Original challenge brief](BRIEF.md) · [Evaluator guide](EVALUATOR_GUIDE.md)
