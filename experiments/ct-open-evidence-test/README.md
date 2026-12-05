# CT Open evidence test

Does structured evidence from Claims improve a language model's forecasts of clinical trial results?

This folder holds the test of that question on [CT Open](https://ct-open.net), the clinical trial outcome prediction benchmark of Wang et al. 2026 (arXiv:2604.16742).

## Status

**Draft plan (draft 3, 6 December 2026), not frozen. Nothing has been run.** The plan is published before any forecast is requested, so that the test cannot be shaped by its results. It says how the freeze is timestamped so that this can be verified, and lists what changed since the first draft of 1 December.

## Contents

| File | What it is |
|---|---|
| `ANALYSIS_PLAN.md` | The analysis plan: background and data, hypotheses, sample, forecaster, arms, paper set and card stack, contamination and no-search checks, measures, power, stopping rules, how the freeze is verified, and what we will report for each outcome |
| `sample_questions.csv` | The 1,805 CT Open questions we forecast, one row each, with the trial's registry number, the question type, the first public result date and one column per model. No answers. Derived from the CT Open datasets (CC BY 4.0, Wang et al. 2026) |

## Still to come

- The frozen version of the plan, with the freeze manifest (hashes of the question list, the paper list, the cards, the prompts and the code) and its timestamps
- The forecasting harness and the analysis script
- The counting and power scripts behind the numbers in the plan
- Run logs and results

How the papers behind the cards were selected, and how cards are built from them, is not published. The paper list and the cards are fixed by hash before any run.
