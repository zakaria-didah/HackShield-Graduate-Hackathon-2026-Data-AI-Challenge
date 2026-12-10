# HackShield E2 submission

| Deliverable | Location |
| --- | --- |
| Complete source and tests | [Squad branch](https://github.com/zakaria-didah/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/tree/BRANCH_digital-gangsters) |
| Installation, demo and input formats | [README](README.md) |
| Technical report with editable registration fields | [PDF](report/vericlaim.pdf) · [LaTeX source](report/vericlaim.tex) |
| Synthetic test results, timing and errors | [Measured results](results/evaluation.json) · [Evaluation scenarios](evaluation/scenarios.json) |
| Covered decision with source references | [Replayable JSON bundle](results/example-decision.json) |
| Evidence contract and automated checks | [JSON Schema](contracts/evidence-store.schema.json) · [Regression tests](tests/test_pipeline.py) |

## Five-minute demonstration

1. Run `python -m vericlaim demo`. Start with CLM-SYN-001. Trace the €1,850 estimate and €300 deductible through C-01 and C-05 to the €1,550 payout.
2. Run `python -m vericlaim replay results/example-decision.json`. Open the bundle and follow an evidence ID to the repair estimate. The replay function receives the serialized EvidenceStore.
3. Compare CLM-SYN-002 with CLM-SYN-003 in the demo. A missing estimate gives a zero score and an unknown risk band. Two independent comparisons against the quote give 0.80 and trigger specialist review. CLM-SYN-004 demonstrates an exclusion under C-02.
4. Run `python -m vericlaim process data/sample-claim`. The form and attachments are readable. The registered policy period is unavailable, and the output explains the referral.
5. Run `python -m unittest discover -s tests -v` and `python -m evaluation`. Compare the four supplied cases with the eight separate stress scenarios. The report discusses the false positive and missed referral.

## Registration copy

The public PDF leaves the registered team name, member names and emails blank. Open a downloaded copy in a PDF form viewer to fill these fields and save the completed copy privately. The optional `report/private/` directory is ignored by Git.

To rebuild the blank report after editing its LaTeX source, run `pdflatex -output-directory=report report/vericlaim.tex` twice from the repository root. The prototype and its tests run independently of LaTeX.
