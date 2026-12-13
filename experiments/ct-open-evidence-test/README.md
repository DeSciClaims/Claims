# CT Open evidence test

Does structured evidence from Claims improve a language model's forecasts of clinical trial results?

This folder holds the test of that question on [CT Open](https://ct-open.net), the clinical trial outcome prediction benchmark of Wang et al. 2026 (arXiv:2604.16742).

## Contents

| File | What it is |
|---|---|
| `ANALYSIS_PLAN.md` | The analysis plan: background and data, hypotheses, sample, forecaster, arms, paper set and evidence block, contamination and no-search checks, measures, power, stopping rules, how the freeze is verified, what was run before it, and what we will report for each outcome |
| `sample_questions.csv` | The 1,805 CT Open questions we forecast, one row each, with the trial's registry number, the question type, the first public result date and one column per model. No answers. Derived from the CT Open datasets (CC BY 4.0, Wang et al. 2026) |
| `manifest.json`, `manifest.json.ots` | Added at the freeze: the SHA-256 hash of every frozen item, and the OpenTimestamps proof that the manifest existed before the first scored request |
| `ANALYSIS_PLAN_v2.md` | Version 2 of the analysis plan, for the second run (see below) |
| `manifest_v2.json`, `manifest_v2.json.ots` | The manifest of the second freeze and its OpenTimestamps proof, made before the first scored request of the second run |

## Version 2

- **Version 2 of the plan** is [`ANALYSIS_PLAN_v2.md`](ANALYSIS_PLAN_v2.md). The first run under version 1 found no gain from the evidence block on GPT-5.1 (difference in combined ROC AUC -0.004, p = 0.73). Version 2 fixes the changes we made in response, before the second run: an open-weight replication model, two cards per trial on the genetic and mouse-model evidence for the drug's target, an evidence block of strong results only, and a revised paper order. It says why the second run is exploratory, and that it tests the open-weight model first and GPT-5.1 only if the test on the open-weight model shows a gain. Version 1 stays as published.

## Still to come

- The prompts, the forecasting script, the checks and the analysis script, which the manifest fixes by hash
- Run logs, forecast files and results, of the first and the second run

How the papers behind the evidence were selected, and how cards are built from them, is not published. The paper list and the evidence blocks are fixed by hash before any run.
