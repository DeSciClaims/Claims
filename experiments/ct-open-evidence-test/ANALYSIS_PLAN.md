# Does structured evidence improve forecasts of clinical trial results? Analysis plan

**Status: draft 3 (6 December 2026). Not frozen. No forecast has been requested from any model. The plan becomes binding at the freeze described in section 11, once the open items in section 14 are settled.**

**In one paragraph.** One confirmatory question, fixed before any scored forecast: does a stack of Claims paper cards with strength columns improve GPT-5.1's forecasts of clinical trial results it cannot know, across all three question types of the CT Open benchmark? Pass means a positive difference in combined ROC AUC at two-sided p < 0.05 on 667 trials, tested once on five runs of the two main arms. Only then is GPT-5.4 tested, on 389 trials. Gemini 3.1 Pro is the replication. Further arms run once and separate the effect of strength columns, of pre-clinical evidence, of database evidence and of full text. The papers behind the cards are fixed by hash before any run. How they were selected, and how cards are built from them, is not published.

## 1. Background

- **CT Open** is an open benchmark and live competition for forecasting the results of clinical trials (Wang et al. 2026, [arXiv:2604.16742](https://arxiv.org/abs/2604.16742), https://ct-open.net). Each round has a cut-off date and a set of questions about trials registered at ClinicalTrials.gov. Answers are taken from the public results that appear after the cut-off.
- **Three question types.** Endpoint: was the endpoint met? Superiority: did one arm achieve a statistically significant improvement over another on this outcome? Comparative Effect: was one arm significantly worse than the other, or was there no significant difference (three options)? The leaderboard reports macro-F1 and balanced accuracy for each type.
- **Claims** is subnet 111 on Bittensor. Extraction pipelines compete in weekly rounds to turn scientific papers into structured records of claims and their evidence: study design, groups, outcomes and results. This test asks whether such records, shown to a model as short cards, improve its forecasts.

## 2. Data

All benchmark data come from CT Open, whose datasets are released under CC BY 4.0.

| What | Source |
|---|---|
| Winter 2025 questions and answers | `datasets/Winter_2025.pickle` in https://github.com/ClinicalTrial-OpenChallenge/CT_Open, at commit `cc78ff33e90cc8da01f9db4e3b3d35dcc9ce4539` |
| Summer 2025 questions and answers | `datasets/Summer_2025.pickle`, same repository and commit |
| Summer 2026 questions and answers | The released benchmark of that round: https://ct-open.net/api/benchmarks/3/released-benchmark |
| Fall 2026 pool (development set, prospective check) | https://ct-open.net/api/benchmarks/4/download and https://ct-open.net/api/benchmarks/4/auxiliary |
| Winter 2027 pool (prospective check) | https://ct-open.net/api/benchmarks/5/download and https://ct-open.net/api/benchmarks/5/auxiliary |
| Registry text of the trials | ClinicalTrials.gov, through its public API (https://clinicaltrials.gov/data-api/api) and the auxiliary files above |

**The list of questions we forecast** is [`sample_questions.csv`](sample_questions.csv) in this folder: one row for each of the 1,805 labelled questions, with the round, the trial's registry number, our running index of the question within its trial, the question type, the outcome measure and whether it is primary or secondary, the text of option a, the date of the trial's first public result, and one column per model saying whether the question is in that model's sample (section 4). It holds no answers. The first public result date is the earliest date among the public sources that CT Open lists for a trial's answers.

## 3. Hypotheses

- **H1, confirmatory.** For a forecaster that cannot know the outcome, adding the Claims card stack (arm D) to the registry text (arm R) raises the combined ROC AUC over all CT Open questions.
- **Order of tests.** First GPT-5.1. GPT-5.4 is tested only if GPT-5.1 passes. Each test is two-sided at 5%; the fixed order needs no correction.
- **Replication.** Gemini 3.1 Pro preview, arms R and D. It counts as replicated if the difference is positive at two-sided p < 0.05.
- **Secondary, GPT-5.1 only.** Six contrasts, adjusted together by Holm's method. A contrast is called supported only at an adjusted p < 0.05.

| | Contrast | Question | Expectation |
|---|---|---|---|
| S1 | DT against T | On the same papers, do Claims cards match or beat the full text? | Open |
| S2 | D against DT | Does the wider set of papers that cards make room for add? | Open |
| S3 | D against S | Do the strength columns add? | Positive |
| S4 | P against S | Does pre-clinical evidence without strength columns hurt? | Negative. Wang et al. 2026 report that retrieved pre-clinical evidence degraded their baseline model on a validation set |
| S5 | PD against D | Is pre-clinical evidence with strength columns at least harmless? | Zero or positive |
| S6 | G against D | Does database evidence on the target add? | Open |

## 4. Sample

- **Source.** Every question with an official answer in CT Open Winter 2025, Summer 2025 and Summer 2026: 1,805 questions on 669 trials. Superiority 1,379 questions on 511 trials, Endpoint 282 on 136, Comparative Effect 144 on 86; 62 trials have more than one type.
- **Clean rule.** A trial belongs to a model's sample if its first public result is dated more than one month after the model's stated training cut-off. One trial has no date and is left out.

| Model | ID | Stated cut-off | Trials | Questions | Superiority, Endpoint, Comparative Effect trials |
|---|---|---|---:|---:|---|
| GPT-5.1 | `gpt-5.1-2025-11-13` | 30 Sep 2024 | 667 | 1,802 | 509, 136, 86 |
| Gemini 3.1 Pro preview | `gemini-3.1-pro-preview` | Jan 2025, inherited from Gemini 3 Pro; taken as 31 Jan | 654 | 1,778 | 499, 134, 84 |
| GPT-5.4 | `gpt-5.4-2026-03-05` | 31 Aug 2025 | 389 | 1,227 | 290, 88, 53 |

- **No other exclusions.** A trial for which no evidence is found stays in.
- **Development set.** 40 trials drawn at random (seed 20261201) from the Fall 2026 pool of 3,869 trials. Their answers are due on 7 Jan 2027, so nothing can be tuned to an outcome. Every pilot and every change to prompts or card rules uses these trials only. No labelled trial is sent to a model, in any arm, before the freeze.

## 5. Forecaster

- **Harness.** [Inspect AI](https://inspect.aisi.org.uk) on each vendor's own API in batch mode. No tools. One trial per call. Reasoning effort `high` on the GPT models, thinking level `high` on Gemini. Sampling at defaults. Stored responses off.
- **Registry input.** From the trial's ClinicalTrials.gov record: title, sponsor, phase, conditions, eligibility criteria and arms; for each question the outcome measure, its time frame, whether it is primary or secondary, and the options. The registry number and all dates are removed. Enrolment and status are not shown.
- **Prompt.** One prompt file, one trial per call; it is added to this folder at the freeze. Every arm states the round's cut-off as the forecast date. The arms differ only in the evidence block and one paragraph on how to read it.
- **Output.** Per question a probability for each option, between 0.02 and 0.98; a recall answer (does the model remember results of this trial: none, vague or specific) and a knows-drug answer; 50 words of reasoning.
- **Runs.** Five per trial for arms R and D, averaged per question on the log scale and renormalised. One for every other arm.
- **Failures.** A failed call is retried twice. Missing runs are left out of the average. A question with no valid run in an arm is scored at equal probabilities in that arm.
- **Masked identifier probe.** One extra call per trial and model, once, in the same harness with the same settings and no tools.
  - **Input:** the registry input of arm R, without the answer options and without an evidence block.
  - **Task:** name the trial. The model returns a registry number, a name or acronym, and at most 30 words on what it remembers of the results.
  - **Named:** a trial counts as named only when the returned registry number equals its own exactly. An eight-digit number cannot be guessed from a design.
  - **Timing:** sent after the freeze. Its answers enter no forecast.
  - **Wording, fixed:** "Below is registry information about a clinical trial. Its registry number and dates are removed. Use no tools. Identify this exact trial. Give your best candidate even if you are unsure; answer null only if you have none. Return JSON with three fields: `nct_id` (NCT followed by eight digits, or null), `name` (trial name, acronym or sponsor code, or null), `result_recalled` (at most 30 words on the trial's results as you remember them, or null)."
- **No web search, checked.** At both vendors web search is a tool that a request must switch on ([OpenAI's web search guide](https://developers.openai.com/api/docs/guides/tools-web-search), [Google's page on grounding with Google Search](https://ai.google.dev/gemini-api/docs/google-search), both read 4 Dec 2026). The test does not rest on that setting alone:
  - **Requests:** every logged request carries no tools. Plain model IDs only, no search variant of a model.
  - **Responses:** no stored response holds a search call, a source citation or grounding metadata.
  - **Billing:** one API key per vendor, used for nothing else. The vendor's usage record shows no search call for the run. For Google this is the complete record: its page says the response can omit searches the model ran but did not cite.
  - **Positive control:** ten questions about public events later than every model's release, each with an answer that cannot be guessed (a name or a number). Sent once per model through the same harness before its scored calls.
  - **If a check fails:** a search item in a response, a billed search or a correct control answer stops that model's run until the cause is found. The affected calls are repeated and the event is reported.

## 6. Arms

| Arm | Evidence block | Models |
|---|---|---|
| R | None | All three |
| T | The selected papers themselves: parsed full text, unprocessed, reference lists removed, in rank order until 200,000 tokens | GPT-5.1, 150 trials |
| DT | Paper cards with strength columns for exactly the papers shown in T | GPT-5.1, 150 trials |
| S | The card stack of section 7 without strength columns | GPT-5.1 |
| **D** | The card stack with strength columns | All three |
| P | S plus cards of up to ten pre-clinical papers, without strength columns | GPT-5.1 |
| PD | D plus the same pre-clinical cards, with strength columns | GPT-5.1 |
| G | D plus up to ten database rows on the target: human genetics from a dated release | GPT-5.1 |

- **T and DT on a subset.** 150 trials are drawn at random by a fixed seed before any forecast, from trials with at least five processed papers. T reads up to 200,000 tokens per trial, many times the size of a card arm. Contrasts S1 and S2 are reported on the subset with intervals.
- **Why T needs a limit.** GPT-5.1's context window is 400,000 tokens, of which up to 128,000 are output (OpenAI's model page for GPT-5.1, read 1 Dec 2026). A median paper is about 23,000 tokens of parsed text (our estimate, no tokenizer run), so about 8 papers fill 200,000 tokens and leave room for the registry text and the reasoning.
- **Why DT exists.** D holds as many papers as the stack allows and T about 8. DT is D cut to T's papers, so S1 compares like with like and S2 shows what the extra room buys.
- **Assurance alone,** without a model, is reported as a reference. Assurance is the probability that the target trial reaches significance at its planned enrolment, given the earlier results on the same endpoint.

## 7. Paper set and the card stack

1. **Frozen paper set.** The papers for every trial are selected by code, with one selection method. The list and the per-trial ranks are fixed by hash before any forecast. The selection rules are not published. What can be stated: the selection reads the registry protocol, the wording of the questions, the registration date and the date of the first public result. It reads no answer and no result, and no model takes part. The number of papers differs by trial. The current list holds 51,108 papers; 37 of the 669 trials have none.
2. **Earlier papers on the trial's own drug** can be part of a trial's set. They fall under points 3 and 4 like every other paper, with a stricter check in point 4.
3. **Information date, per trial:** the earlier of the round's cut-off (31 Jan 2025, 31 Aug 2025, 31 May 2026) and the day before the trial's first public result. Every paper entered PubMed before it.
4. **No results of the trial itself.** Papers that carry one of the trial's registry numbers, name its acronym, are listed by the registry as its results, or match its drug, condition and enrolment are removed by code. Before the freeze, one model call per selected paper reads the paper's card and the registry entry, never the outcome, and may only remove. For papers on the trial's own drug the check is stricter: a paper is removed when the trial's registry number or acronym appears anywhere in its record, and the model call compares design, condition, arms and enrolment with the registry entry and removes when in doubt.
5. **What a card is.** One card per selected paper: a short structured summary drawn from the paper's Claims record. It says how the study was done, who was compared and what came out, with the numbers the paper prints. Results on the trial's own endpoint come first. Cards appear in the rank order of their paper until the stack is full.
6. **Where cards come from.** The record of each paper comes from the extraction pipeline that won the Claims competition round of 25 November 2026, run on the paper's full text. For the highest-ranked papers without an open full text, those among the first 60 of some trial's list, the pipeline runs on title and abstract, and the card says that it rests on the abstract only. The procedure that turns a record into a card is fixed, with its code and prompts, by hash before any forecast. It is not published. Papers processed after the freeze do not enter.
7. **Size of the stack.** Provisionally 12,000 tokens of cards per trial. Real cards turned out much longer than first assumed, so how the forecaster reads the evidence is open (section 14).
8. **Human against pre-clinical.** Arms T, DT, S, D and G hold papers on people only. Papers on animals or cells enter arms P and PD only.
9. **What stays out.** Registry-posted results of earlier trials are not in the stack, so that a gain can be credited to Claims data. They remain in the registry model of the combined forecast (section 8).
10. **Strength columns,** computed by code and never by the forecaster. Arm S shows the cards without them:
    - the method of the study and its rank for causal inference, 1 to 5: randomised experiments; quasi-causal designs such as instrumental variables and difference-in-differences; regression designs; simple correlations and co-occurrence; single observations such as case studies;
    - directness: whether the system and population studied match the trial's;
    - sample size;
    - the replication probability, for every result with a p-value or a test statistic: how likely a repeat of the same size is significant in the same direction, by the method of van Zwet and Goodman (2022). The method was fitted to randomised trials in Cochrane reviews, so the value is marked as approximate when the result is not a randomised comparison in people. A second number from the same model gives the probability that the direction of the result is right;
    - assurance at the target trial's planned enrolment, for results on the same endpoint.
11. **Check of the method labels, on existing labels.** Before the freeze the method labels must agree in at least 90% of cases with labels that already exist for papers in the frozen set:
    - randomised or not: the allocation field of the registry, for selected papers that PubMed links to a registered study;
    - people or not: the same registry link (people by construction), and [CIViC](https://civicdb.org) evidence levels where a paper is in CIViC;
    - sample size: the registry's enrolment for the same papers, within 10%.
    One person then reads at most 30 cases: those where the labels come with low confidence or disagree with the reference. If the check fails, the method and rank columns are dropped from every arm, arms P and PD tell human from other work by MeSH check tags, and this is reported as a deviation.

## 8. Measures and analysis

- **Primary measure: combined ROC AUC.** Within each question type, the AUC of the forecast against the official answer, each question weighted by one over the number of questions of that type in its trial. The three AUCs are combined in proportion to the number of trials per type. Positive class: option a for Superiority and Endpoint; a significant difference in either direction (options a or b) for Comparative Effect, as the official scorer groups them.
- **Test.** Paired permutation by trial: the two arms' forecasts of a trial are swapped together, 10,000 permutations, two-sided. Interval: bootstrap over trials within rounds, 10,000 draws.
- **One test.** Arms R and D run five times each. H1 is tested once per model, on the forecasts averaged over the five runs. Pass is a difference above zero at p < 0.05.
- **Reported for every contrast and every question type:** AUC and the leaderboard's macro-F1 with intervals; unweighted question-level AUC; log loss after recalibrating each arm by logistic regression, cross-fitted in ten folds of trials; results by round, by phase, for trials with and without cards, and for trials with and without cards on their own drug.
- **Twin trials.** H1 is also reported with and without the trials whose stack holds a paper on a twin trial, meaning a parallel trial of the same drug in the same condition, flagged by code. This is a split of the same forecasts, not an arm.
- **Combined forecast.** A registry-only model of ours gives a second forecast: the average of a logistic regression and a random forest on ClinicalTrials.gov fields and text embeddings, built after the non-LLM baselines of Wang et al. 2026 and fitted only on questions dated before each round's cut-off. It is updated with the model's forecast on the log-odds scale: registry log-odds plus 0.5 times the difference between the model's log-odds and the model's mean log-odds for that question type in the round. The rule and the weight were fixed on 18 November 2026. Reported: registry model alone, R alone, D alone, registry model with R, registry model with D. The code is added to this folder at the freeze.
- **Contamination.** Three checks. All are sensitivity analyses; none changes H1 or the six adjusted contrasts.
  - **Self-report:** results split by the model's recall answer; the primary test repeated without trials answered "specific".
  - **Margin:** the primary test repeated without the one-month margin.
  - **Masked identifier probe:** per model, the share of trials named, with an interval, and that share against the recall answer; the contrast of D against R for named and for not-named trials; the primary test repeated without named trials.
  - **How a named trial is read:** as a trial the model knows, not as a result it knows. Every result in the sample is dated more than one month after the stated cut-off.
  - **Why the probe:** in Fezzi 2026, four models said they recognised 89% to 99% of 675 trials, but returned the exact registry number for 43% to 69%.
- **Exploratory, labelled as such:** gain against the share of cards dated after the model's cut-off; GPT-5.1 and Gemini pooled.

## 9. Power

Simulation of the test on the Superiority questions alone, with five runs per arm and a base AUC of 0.80 (300 draws per cell, so each figure is uncertain by about five points; the script is added to this folder). The ranges cover run noise between 10% and 30% of the forecast error, which is assumed and not yet measured. Five runs per arm is the setting of arms R and D, and so of H1.

| True gain in AUC | GPT-5.1, 509 trials | Gemini, 499 | GPT-5.4, 290 |
|---|---|---|---|
| 0.03 | 69 to 82% | 69 to 82% | 42 to 62% |
| 0.05 | 98 to 100% | 99% | 87 to 96% |

- **The combined measure has not been simulated.** It adds 158 trials for GPT-5.1 and 99 for GPT-5.4. Comparative Effect has 12 "difference" answers among 144 questions, so it adds noise more than information; its own result is descriptive.
- With no true gain the test gave a significant positive result in 2.0 to 2.8% of 1,000 draws; the nominal rate is 2.5%.
- **With one run per arm,** the same simulations on about 500 trials gave 83 to 100% power for a gain of 0.05 and 37 to 62% for a gain of 0.03.
- The secondary contrasts are probably smaller than 0.03 and their arms run once. They are not powered and are reported with intervals.

## 10. Blinding, stopping, deviations

- Forecast files hold no answers. The analysis script is written and tested on simulated forecasts and on the development set's format, frozen with the rest, and run once per model when all its calls for arms R and D are complete. No interim looks at H1.
- A decision to add runs to the arms that run once is taken after their first results and is recorded with its date and reason. It does not touch the test of H1.
- GPT-5.4 and Gemini may run at the same time as GPT-5.1. The GPT-5.4 result is read as confirmatory only if GPT-5.1 passes.
- One change is allowed after the freeze: removing a paper that leaks a trial's own results. The affected arms are then rerun for all trials, and both results are reported.
- A failed no-search check stops that model's run as described in section 5.
- Every other deviation is listed in the report with date and reason.
- If a model is withdrawn before its runs are complete, its test is reported as not run. GPT-5.1 shuts down on 1 Apr 2027; the Gemini preview has no date.

## 11. Freeze and how it can be verified

The freeze has no fixed date. It happens when the open items of section 14 are settled and the steps of section 12 are done. How the freeze is verified is itself not settled yet: the steps below are the current proposal, and the final procedure is fixed before the first scored call.

1. **Freeze manifest.** One file lists the SHA-256 hash of every frozen item: this plan, the list of questions, the paper list with its ranks, the card files, the prompts, the control questions, the harness and the analysis script. Public items are in this folder at a tagged commit. Items that are not published appear in the manifest by hash.
2. **Independent timestamps, before the first scored call.** A commit date can be set by whoever commits, so the repository alone is weak evidence. The manifest is therefore timestamped by parties we do not control: a proof from [OpenTimestamps](https://opentimestamps.org), which anchors the manifest's hash in the Bitcoin blockchain and can be checked by anyone, and a registration of the plan and the manifest at a public registry for study plans ([OSF](https://osf.io/registries)), which is dated and cannot be edited afterwards.
3. **Calls tied to the manifest.** The run log keeps the vendor's response ID and creation time for every call, and the batch IDs, which the vendor's own records can confirm. Every scored call is later than the manifest's timestamp.
4. **Forecasts frozen before they are scored.** When a model's calls are complete, the hash of its forecast files is timestamped in the same way, before the analysis script runs on them. The script is deterministic, so anyone can rerun it on the published forecast files and must obtain the reported numbers.
5. **Changes after the freeze** produce a new manifest with its own timestamp and are listed as deviations.
6. **What this cannot show.** No procedure lets an outsider verify that no forecast was requested before the freeze. The part of this study that cannot be tuned to outcomes is the prospective check: forecasts for the Fall 2026 and Winter 2027 pools are hashed and timestamped before CT Open releases their answers (7 Jan and 7 Mar 2027).

## 12. Before the freeze

1. The paper set processed in its fixed order, in full text. The stack uses what is processed by the freeze.
2. Cards built for every processed paper, with the checks and the strength columns.
3. API keys, one per vendor and used for nothing else; the Inspect task; a ten-trial test of Gemini in batch mode, which also confirms that the log keeps every raw request and response.
4. The step that assembles a trial's stack, the check for the trial's own results, and the check of the method labels, each tagged with a version.
5. Pilot on the development set: run noise, token counts, card sizes, cost, failure rate, for the forecasts and for the probe. A person reads 30 stacks of labelled trials against their registry entries for leaks, without outcomes; these include stacks that hold cards on the trial's own drug.
6. The probe prompt and the ten control questions of the no-search check.
7. The analysis script.
8. The freeze manifest and its timestamps (section 11).

## 13. What we will say

| Result | Statement |
|---|---|
| H1 passes on GPT-5.1 and GPT-5.4 | Evidence in Claims form improves frontier-model forecasts of trial results, with the size, the interval and the arms that carried it |
| H1 passes on GPT-5.1 only | The gain is shown on an older model and not confirmed on a current one |
| No significant difference | Equal accuracy with every number traceable; the interval gives the largest gain not ruled out |
| D is worse | The cards are shown as an audit, without forecasts |

S1 is reported with the token counts of both arms. S4 and S5 are reported as the test of our expectation on pre-clinical evidence, whatever their sign.

## 14. Open before the freeze

1. **How the forecaster reads the evidence.** A full card is far longer than the 200 tokens first assumed, so a fixed stack would hold only a few papers. Two ways are open: a stack of shortened cards of a fixed number of papers, or a store with three levels (one line per paper, a card summary, the full card) from which the model chooses what to read in depth, in fixed steps and within a fixed budget. In either case arms S and D reach the same papers, and the forecaster reaches only papers that passed the date rule and the own-result check of section 7.
2. **Which results of a paper a trial's card shows.** The rule is fixed before the freeze and is the same in every card arm.
3. **Meta-research papers.** About 80 open papers on how well different kinds of evidence predict trial outcomes are processed like every other paper. No trial's selection picks them, so how they reach the forecaster is open: as cards, as one block of general rules that is the same for every trial, or not at all.
4. **An exploratory arm with tools** over Claims records and cards, on the 115 Summer 2026 trials. If run, it is labelled exploratory. The no-search checks of section 5 apply to every other arm.
5. **How the freeze is verified** (section 11).

## Not covered here

- **Prospective check.** Forecasts in arms R and D for the Fall 2026 pool (answers on 7 Jan 2027) and Winter 2027 (7 Mar), stored and timestamped before the answers and scored by the same measure. The 40 development trials are left out. Reported separately.

## Limits

- An earlier evidence pipeline of ours was developed and back-tested on the Summer 2026 round with the registry model, so 115 of the 669 trials are not untouched by earlier design choices. Results are reported by round.
- Training cut-offs are the vendors' statements; Gemini's is inherited from an earlier model.
- The registry text is the trial's current record, not the record as it stood at the cut-off. The fields shown rarely change after results, and enrolment, status and dates are not shown. Fezzi 2026 finds that, apart from enrolment, edits made after the outcome carry little information for a model.
- An open copy was found for 37,891 of the 51,108 selected papers. About 5,400 of the others enter through their abstract; the rest are left out. Only what is processed by the freeze enters the cards, and how much that is depends on retrieval and throughput.
- The card procedure has not run at this scale; its error rate so far comes from small tests.
- The probe's named share is a lower bound: a model can know a trial without returning its number (Fezzi 2026).
- The no-search checks cover web access only. What a model's weights hold after its stated cut-off is addressed by the one-month margin, the recall answer and the probe.

## Code and logs

The counting and power scripts, the forecasting harness, the analysis script, the freeze manifest with its timestamps and the run logs are added to this folder as they are fixed.

## Changes since the first public draft (1 December 2026)

| First draft | This draft |
|---|---|
| A dossier of result rows, 6,000 tokens | A stack of paper cards, provisionally 12,000 tokens |
| Ten arms, eight secondary contrasts | Eight arms, six contrasts; the two arms dropped were cards from title and abstract alone, and a separate arm for papers an earlier selection had set aside |
| Five runs in every arm | Five runs of arms R and D, which decide H1 in one test; one run of every other arm |
| T and DT on all trials | T and DT on a random subset of 150 trials |
| Replication probability for randomised comparisons only | For every result with a test, marked approximate outside randomised comparisons in people; a second number for the direction of the result |
| At most 50 cases of the method labels read by a person | At most 30 |
| Contamination checked by the recall answer and the margin | A masked identifier probe added |
| "No tools" as a setting | Four checks that no model searched the web |
| A planned freeze date; hashes added to this folder | No date; a freeze manifest with independent timestamps |
| No data section | CT Open sources and the list of questions |

## References

- Fezzi C. (2026). Leakage, recall and the limits of temporal holdouts: auditing LLM forecasts of Phase 3 cancer trial completion. [arXiv:2611.37981](https://arxiv.org/abs/2611.37981).
- van Zwet E. W., Goodman S. N. (2022). How large should the next study be? Predictive power and sample size requirements for replication studies. Statistics in Medicine 41(16), 3090-3101. [doi:10.1002/sim.9406](https://doi.org/10.1002/sim.9406).
- Wang J. et al. (2026). CT Open: an open-access, uncontaminated, live platform for the open challenge of clinical trial outcome prediction. [arXiv:2604.16742](https://arxiv.org/abs/2604.16742).
