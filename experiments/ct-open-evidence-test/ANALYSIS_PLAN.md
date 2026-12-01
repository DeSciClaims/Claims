# Does structured evidence improve forecasts of clinical trial results? Analysis plan

**Status: draft of 1 December 2026. Not frozen. No forecast has been requested from any model. The plan becomes binding when the open items in section 11 are settled and the hashes of the sample file, the paper list, the prompts and the code are added to this folder.**

**In one paragraph.** One confirmatory question, fixed before any scored forecast: does a dossier of Claims rows with strength labels improve GPT-5.1's forecasts of trial results it cannot know, across all three question types of the CT Open benchmark? Pass means a positive difference in combined ROC AUC at two-sided p < 0.05 on 667 trials. Only then is GPT-5.4 tested, on 389 trials. Gemini 3.1 Pro is the replication. Further arms separate the effect of structure, of strength labels, of pre-clinical evidence, of database evidence and of full text. The papers behind the dossiers are fixed by hash before any run; how they were selected is not published before the results.

CT Open is the clinical trial outcome prediction benchmark of Wang et al. 2026 (arXiv:2604.16742, https://ct-open.net).

## 1. Hypotheses

- **H1, confirmatory.** For a forecaster that cannot know the outcome, adding the Claims dossier (arm D) to the registry text (arm R) raises the combined ROC AUC over all CT Open questions.
- **Order of tests.** First GPT-5.1. GPT-5.4 is tested only if GPT-5.1 passes. Each test is two-sided at 5%; the fixed order needs no correction.
- **Replication.** Gemini 3.1 Pro preview, arms R and D. It counts as replicated if the difference is positive at two-sided p < 0.05.
- **Secondary, GPT-5.1 only.** Eight contrasts, adjusted together by Holm's method. A contrast is called supported only at an adjusted p < 0.05.

| | Contrast | Question | Expectation |
|---|---|---|---|
| S1 | DT against T | On the same papers, do Claims rows match or beat the full text? | Open |
| S2 | D against DT | Does the wider paper set that rows make room for add? | Open |
| S3 | D against S | Do the strength labels add? | Positive |
| S4 | P against S | Does pre-clinical evidence without labels hurt? | Negative, as in the CT Open authors' pilot runs |
| S5 | PD against D | Is pre-clinical evidence with labels at least harmless? | Zero or positive |
| S6 | G against D | Does database evidence on the target add? | Open; it added nothing to our registry model in an earlier test |
| S7 | D against A | Do records from full text add to records from abstracts? | Open |
| S8 | K against D | Do the papers that the main selection sets aside add? | No |

## 2. Sample

- **Source.** Every question with an official label in CT Open Winter 2025, Summer 2025 and Summer 2026: 1,805 questions on 669 trials. Superiority 1,379 questions on 511 trials, Endpoint 282 on 136, Comparative Effect 144 on 86; 62 trials have more than one type.
- **Clean rule.** A trial belongs to a model's sample if its first public result is dated more than one month after the model's stated training cut-off. One trial has no date and is left out.

| Model | ID | Stated cut-off | Trials | Questions | Superiority, Endpoint, Comparative Effect trials |
|---|---|---|---:|---:|---|
| GPT-5.1 | `gpt-5.1-2025-11-13` | 30 Sep 2024 | 667 | 1,802 | 509, 136, 86 |
| Gemini 3.1 Pro preview | `gemini-3.1-pro-preview` | Jan 2025, inherited from Gemini 3 Pro; taken as 31 Jan | 654 | 1,778 | 499, 134, 84 |
| GPT-5.4 | `gpt-5.4-2026-03-05` | 31 Aug 2025 | 389 | 1,227 | 290, 88, 53 |

- **No other exclusions.** A trial for which no evidence is found stays in.
- **Development set.** 40 trials drawn at random (seed 20261201) from the Fall 2026 pool of 3,869 trials. Their answers are due on 7 Jan 2027, so nothing can be tuned to an outcome. Every pilot and every change to prompts or dossier rules uses these trials only. No labelled trial is sent to a model, in any arm, before the freeze.

## 3. Forecaster

- **Harness.** Inspect AI on each vendor's own API in batch mode. No tools. One trial per call. Reasoning effort `high` on the GPT models, thinking level `high` on Gemini. Sampling at defaults. Stored responses off.
- **Prompt.** One prompt file, one trial per call; it is added to this folder at the freeze. Every arm states the round's cut-off as the forecast date. The arms differ only in the evidence block and one paragraph on how to read it. The registry input is masked: no registry ID.
- **Output.** Per question a probability for each option, between 0.02 and 0.98; the recall and knows-drug answers; 50 words of reasoning.
- **Runs.** Five per trial and arm, averaged per question on the log scale and renormalised.
- **Failures.** A failed call is retried twice. Missing runs are left out of the average. A question with no valid run in an arm is scored at equal probabilities in that arm.

## 4. Arms

| Arm | Evidence block | Models |
|---|---|---|
| R | None | All three |
| T | The selected papers themselves: parsed full text, unprocessed, in rank order until 200,000 tokens; the abstract where we hold no full text | GPT-5.1 |
| DT | Claims rows with strength columns for exactly the papers shown in T | GPT-5.1 |
| S | Rows for the trial's selected human-evidence papers, in rank order up to the row budget, without strength columns: arms, n, effect, interval, p, population, endpoint, time point, date, source link | GPT-5.1 |
| **D** | S plus the strength columns of section 5 | All three |
| K | D plus rows from up to ten papers per trial from a second frozen list, which holds papers the main selection sets aside | GPT-5.1 |
| P | S plus pre-clinical rows, without strength columns | GPT-5.1 |
| PD | D plus the same pre-clinical rows, with strength columns | GPT-5.1 |
| G | D plus database rows on the target: human genetics from a dated release | GPT-5.1 |
| A | D, with every row taken from the record of the paper's title and abstract | GPT-5.1 |

- **Why T needs a limit.** GPT-5.1's context window is 400,000 tokens, of which up to 128,000 are output (OpenAI's model page, read 1 Dec). A median paper is about 23,000 tokens of parsed text (our estimate, no tokenizer run), so about 8 papers fill 200,000 tokens and leave room for the registry text and the reasoning.
- **Why DT exists.** D holds as many papers as the row budget allows and T about 8. DT is D cut to T's papers, so S1 compares like with like and S2 shows what the extra room buys.
- Assurance alone, without a model, is reported as a reference.

## 5. Paper set and dossier rules

1. **Frozen paper set.** The papers for every trial were selected on 1 Dec 2026 by code. The list, the code and the per-trial ranks are fixed by hash before any forecast. The selection rules are not published before the results. What can be stated now: the selection reads the registry protocol, the wording of the questions, the registration date and the date of the first public result. It reads no label and no result, and no model takes part. The number of papers differs by trial; 79 of the 669 trials have none.
2. **Information date, per trial:** the earlier of the round's cut-off (31 Jan 2025, 31 Aug 2025, 31 May 2026) and the day before the trial's first public result. Every paper entered PubMed before it.
3. **No results of the trial itself.** Papers that carry one of the trial's registry IDs, name its acronym, are listed by the registry as its results, or match its drug, condition and enrolment are removed by code. Before the freeze, one model call per selected paper sees the paper and the registry entry, never the outcome, and may only remove.
4. **Human against pre-clinical.** Arms T, DT, S, D, K and A hold results on people only, by the system label of the record. Results on animals or cells enter arms P and PD only.
5. **Budget.** 6,000 tokens of rows in D, taken in rank order of their paper; no fixed number of papers. K adds up to ten papers from the second list, P and PD up to ten pre-clinical papers, G up to ten database rows. Registry-posted results of earlier trials are not in the dossier; they remain in the registry model of the combined forecast.
6. **Row source.** The record from the extraction pipeline that won the Claims competition round of 25 November 2026, run on the full text, for papers we may process in full; the record from the same pipeline on title and abstract for the others. Rows are computed from records by Claims code. Papers processed after the freeze do not enter. The share of rows per source is reported.
7. **Strength columns,** computed by Claims code and never by the forecaster:
   - the method label (system studied, assignment, arrangement) with its vocabulary version, and the method's rank for causal inference: 1 randomised experiment, 2 controlled or natural assignment, 3 adjusted comparison, 4 unadjusted association, 5 single observations;
   - directness: whether the system and population studied match the trial's;
   - sample size;
   - replication probability at equal sample size, for randomised comparisons with a z-value (Cochrane prior);
   - assurance at the target trial's planned enrolment, for rows on the same endpoint;
   - a measured replication or translation rate for the method class, where one exists.
8. **Labeller gate, on existing labels.** Before the freeze the method labeller must agree in at least 90% of cases with labels that already exist for papers in the frozen set:
   - randomised or not: the allocation field of the registry, for the 4,537 selected papers that PubMed links to a registered study;
   - people or not: the same registry link (people by construction), and CIViC evidence levels where a paper is in CIViC;
   - sample size: the registry's enrolment for the same papers, within 10%.
   One person then reads at most 50 cases: those where the labeller reports low confidence or disagrees with the reference. If the gate fails, the label and rank columns are dropped from every arm, arms P and PD tell human from other work by MeSH check tags, and this is reported as a deviation.

## 6. Measures and analysis

- **Primary measure: combined ROC AUC.** Within each question type, the AUC of the averaged probability against the official label, each question weighted by one over the number of questions of that type in its trial. The three AUCs are combined in proportion to the number of trials per type. Positive class: option a for Superiority and Endpoint; a significant difference in either direction (options a or b) for Comparative Effect, as the official scorer groups them.
- **Test.** Paired permutation by trial: the two arms' forecasts of a trial are swapped together, 10,000 permutations, two-sided. Interval: bootstrap over trials within rounds, 10,000 draws.
- **Pass.** A difference above zero at p < 0.05.
- **Reported for every contrast and every question type:** AUC and the leaderboard's macro-F1 with intervals; unweighted question-level AUC; log loss after recalibrating each arm by logistic regression, cross-fitted in ten folds of trials; results by round, by phase, and for trials with and without a dossier.
- **Combined forecast.** Our registry-based model (v1), fitted only on questions dated before each round's cut-off, updated with R and with D by an update rule fixed on 18 November 2026 (weight 0.5). Reported: v1 alone, R alone, D alone, v1 with R, v1 with D.
- **Contamination.** Results split by the model's recall answer; the primary test repeated without trials answered "specific"; the primary test repeated without the one-month margin.
- **Exploratory, labelled as such:** gain against the share of dossier rows dated after the model's cut-off; GPT-5.1 and Gemini pooled.

## 7. Power

Simulation of the test on the Superiority questions alone, with five runs per arm and a base AUC of 0.80 (300 draws per cell, so each figure is uncertain by about five points; the script is added to this folder). The ranges cover run noise between 10% and 30% of the forecast error, which is assumed and not yet measured.

| True gain in AUC | GPT-5.1, 509 trials | Gemini, 499 | GPT-5.4, 290 |
|---|---|---|---|
| 0.03 | 69 to 82% | 69 to 82% | 42 to 62% |
| 0.05 | 98 to 100% | 99% | 87 to 96% |

- **The combined measure has not been simulated.** It adds 158 trials for GPT-5.1 and 99 for GPT-5.4. Comparative Effect has 12 "difference" answers among 144 questions, so it adds noise more than information; its own result is descriptive.
- With no true gain the test gave a significant positive result in 2.0 to 2.8% of 1,000 draws; the nominal rate is 2.5%.
- If the pilot shows run noise above 30%, runs per arm go from five to ten before the freeze.
- The secondary contrasts are probably smaller than 0.03. They are not powered and are reported with intervals.

## 8. Blinding, stopping, deviations

- Forecast files hold no labels. The analysis script is written and tested on simulated forecasts and on the development set's format, frozen with the rest, and run once per model when all its calls are complete. No interim looks.
- GPT-5.4 and Gemini may run at the same time as GPT-5.1. The GPT-5.4 result is read as confirmatory only if GPT-5.1 passes.
- One change is allowed after the freeze: removing a paper that leaks a trial's own results. The affected arms are then rerun for all trials, and both results are reported.
- Every other deviation is listed in the report with date and reason.
- If a model is withdrawn before its runs are complete, its test is reported as not run. GPT-5.1 shuts down on 1 Apr 2027; the Gemini preview has no date.

## 9. Before the freeze

1. The paper set of 1 Dec processed in its fixed order, in full text and as title and abstract. The dossier uses what is processed by the freeze.
2. API keys, the Inspect task, and a ten-trial test of Gemini in batch mode.
3. Dossier builder, leak check, method labeller and strength columns, each tagged with a version.
4. Pilot on the development set: run noise, token counts, cost, failure rate. A person reads 30 dossiers of labelled trials against their registry entries for leaks, without outcomes.
5. The analysis script.
6. Hashes of this note, the sample file, the paper list, the prompts and the code, added to this folder.

## 10. What we will say

| Result | Statement |
|---|---|
| H1 passes on GPT-5.1 and GPT-5.4 | Evidence in Claims form improves frontier-model forecasts of trial results, with the size, the interval and the arms that carried it |
| H1 passes on GPT-5.1 only | The gain is shown on an older model and not confirmed on a current one |
| No significant difference | Equal accuracy with every number traceable; the interval gives the largest gain not ruled out |
| D is worse | The dossier is shown as an audit, without forecasts |

S1 is reported with the token counts of both arms. S4 and S5 are reported as the test of our expectation on pre-clinical evidence, whatever their sign.

## 11. Open before the freeze

1. **Size of the text arm T:** 200,000 tokens of full text, about 8 papers, with DT as the like-for-like arm. The alternative is to run T on a model with a larger window, on fewer clean trials.
2. **Primary measure:** combined AUC weighted by trials per question type. The alternative is the mean of the three leaderboard macro-F1 scores, which has less power.
3. **Development set:** 40 trials from the Fall 2026 pool.
4. **Row budget for D:** 6,000 tokens. The pilot on the development set shows how many rows that holds.
5. **Freeze date:** planned for Monday 7 December 2026.

## Not covered here

- **Prospective check.** Forecasts in arms R and D for the Fall 2026 pool (answers on 7 Jan 2027) and Winter 2027 (7 Mar), stored before the answers and scored by the same measure. The 40 development trials are left out. Reported separately.
- Testbed B (replication outcomes).

## Limits

- An earlier evidence pipeline of ours was developed and back-tested on the Summer 2026 round with the registry model, so 115 of the 669 trials are not untouched by earlier design choices. Results are reported by round.
- Training cut-offs are the vendors' statements; Gemini's is inherited from an earlier model.
- An open copy was found for 22,488 of the 29,382 selected papers. The other 6,894 enter as title and abstract only, so the full-text contrast rests on a part of the set.

## Code and logs

The counting and power scripts, the forecasting harness, the analysis script, the frozen hashes and the run logs are added to this folder as they are fixed.

