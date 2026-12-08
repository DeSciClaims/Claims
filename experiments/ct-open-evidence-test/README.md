# CT Open evidence test

Does structured evidence from Claims improve a language model's forecasts of clinical trial results?

This folder holds the test of that question on [CT Open](https://ct-open.net), the clinical trial outcome prediction benchmark of Wang et al. 2026 (arXiv:2604.16742).

## Contents

| File | What it is |
|---|---|
| `ANALYSIS_PLAN.md` | The analysis plan: background and data, hypotheses, sample, forecaster, arms, paper set and evidence block, contamination and no-search checks, measures, power, stopping rules, how the freeze is verified, what was run before it, and what we will report for each outcome |
| `sample_questions.csv` | The 1,805 CT Open questions we forecast, one row each, with the trial's registry number, the question type, the first public result date and one column per model. No answers. Derived from the CT Open datasets (CC BY 4.0, Wang et al. 2026) |
| `manifest.json`, `manifest.json.ots` | Added at the freeze: the SHA-256 hash of every frozen item, and the OpenTimestamps proof that the manifest existed before the first scored request |

## Still to come

- The prompts, the forecasting script, the checks and the analysis script, which the manifest fixes by hash
- Run logs, forecast files and results
- The manifest of the second freeze, for the arms that run after the main result

How the papers behind the evidence were selected, and how cards are built from them, is not published. The paper list and the evidence blocks are fixed by hash before any run.
