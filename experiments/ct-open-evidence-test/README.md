# CT Open evidence test

Does structured evidence from Claims improve a language model's forecasts of clinical trial results?

This folder holds the test of that question on [CT Open](https://ct-open.net), the clinical trial outcome prediction benchmark of Wang et al. 2026 (arXiv:2604.16742).

## Status

**Draft plan (draft 3, 4 December 2026), not frozen. Nothing has been run.** The plan is published before any forecast is requested, so that the test cannot be shaped by its results. Its last section lists what changed since the first draft of 1 December.

## Contents

| File | What it is |
|---|---|
| `ANALYSIS_PLAN.md` | The analysis plan: hypotheses, sample, forecaster, arms, paper set and card rules, contamination and no-search checks, measures, power, stopping rules, and what we will report for each outcome |

## Still to come

- The frozen version of the plan, with hashes of the sample file, the paper list, the prompts and the code
- The forecasting harness and the analysis script
- The counting and power scripts behind the numbers in the plan
- Run logs and results

How the papers behind the cards were selected is not published before the results. The list itself is fixed by hash before any run.
