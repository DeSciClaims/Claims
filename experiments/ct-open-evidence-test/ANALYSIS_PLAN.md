# Does structured evidence improve forecasts of clinical trial results? Analysis plan

**Status: draft 3, of 4 December 2026. Not frozen. No forecast has been requested from any model. The plan becomes binding when the open items in section 11 are settled and the hashes of the sample file, the paper list, the prompts and the code are added to this folder. The last section lists what changed since the draft of 1 December.**

**In one paragraph.** One confirmatory question, fixed before any scored forecast: does a stack of Claims paper cards with strength columns improve GPT-5.1's forecasts of trial results it cannot know, across all three question types of the CT Open benchmark? Pass means a positive difference in combined ROC AUC at two-sided p < 0.05 on 667 trials, tested once on five runs of the two main arms. Only then is GPT-5.4 tested, on 389 trials. Gemini 3.1 Pro is the replication. Further arms run once and separate the effect of strength columns, of pre-clinical evidence, of database evidence and of full text. The papers behind the cards are fixed by hash before any run; how they were selected is not published before the results.

CT Open is the clinical trial outcome prediction benchmark of Wang et al. 2026 (arXiv:2604.16742, https://ct-open.net).

## 1. Hypotheses

- **H1, confirmatory.** For a forecaster that cannot know the outcome, adding the Claims card stack (arm D) to the registry text (arm R) raises the combined ROC AUC over all CT Open questions.
- **Order of tests.** First GPT-5.1. GPT-5.4 is tested only if GPT-5.1 passes. Each test is two-sided at 5%; the fixed order needs no correction.
- **Replication.** Gemini 3.1 Pro preview, arms R and D. It counts as replicated if the difference is positive at two-sided p < 0.05.
- **Secondary, GPT-5.1 only.** Six contrasts, adjusted together by Holm's method. A contrast is called supported only at an adjusted p < 0.05.

| | Contrast | Question | Expectation |
|---|---|---|---|
| S1 | DT against T | On the same papers, do Claims cards match or beat the full text? | Open |
| S2 | D against DT | Does the wider set of papers that cards make room for add? | Open |
| S3 | D against S | Do the strength columns add? | Positive |
| S4 | P against S | Does pre-clinical evidence without strength columns hurt? | Negative, as in the CT Open authors' pilot runs |
| S5 | PD against D | Is pre-clinical evidence with strength columns at least harmless? | Zero or positive |
| S6 | G against D | Does database evidence on the target add? | Open; it added nothing to our registry model in an earlier test |

## 2. Sample

- **Source.** Every question with an official label in CT Open Winter 2025, Summer 2025 and Summer 2026: 1,805 questions on 669 trials. Superiority 1,379 questions on 511 trials, Endpoint 282 on 136, Comparative Effect 144 on 86; 62 trials have more than one type.
- **Clean rule.** A trial belongs to a model's sample if its first public result is dated more than one month after the model's stated training cut-off. One trial has no date and is left out.

| Model | ID | Stated cut-off | Trials | Questions | Superiority, Endpoint, Comparative Effect trials |
|---|---|---|---:|---:|---|
| GPT-5.1 | `gpt-5.1-2025-11-13` | 30 Sep 2024 | 667 | 1,802 | 509, 136, 86 |
| Gemini 3.1 Pro preview | `gemini-3.1-pro-preview` | Jan 2025, inherited from Gemini 3 Pro; taken as 31 Jan | 654 | 1,778 | 499, 134, 84 |
| GPT-5.4 | `gpt-5.4-2026-03-05` | 31 Aug 2025 | 389 | 1,227 | 290, 88, 53 |

- **No other exclusions.** A trial for which no evidence is found stays in.
- **Development set.** 40 trials drawn at random (seed 20261201) from the Fall 2026 pool of 3,869 trials. Their answers are due on 7 Jan 2027, so nothing can be tuned to an outcome. Every pilot and every change to prompts or card rules uses these trials only. No labelled trial is sent to a model, in any arm, before the freeze.

## 3. Forecaster

- **Harness.** Inspect AI on each vendor's own API in batch mode. No tools. One trial per call. Reasoning effort `high` on the GPT models, thinking level `high` on Gemini. Sampling at defaults. Stored responses off.
- **Prompt.** One prompt file, one trial per call; it is added to this folder at the freeze. Every arm states the round's cut-off as the forecast date. The arms differ only in the evidence block and one paragraph on how to read it. The registry input is masked: no registry ID.
- **Output.** Per question a probability for each option, between 0.02 and 0.98; the recall and knows-drug answers; 50 words of reasoning.
- **Runs.** Five per trial for arms R and D, averaged per question on the log scale and renormalised. One for every other arm.
- **Failures.** A failed call is retried twice. Missing runs are left out of the average. A question with no valid run in an arm is scored at equal probabilities in that arm.
- **Masked identifier probe.** One extra call per trial and model, once, in the same harness with the same settings and no tools.
  - **Input:** the registry block of arm R as the forecaster sees it (trial fields and the outcome measures of its questions), without the answer options and without an evidence block.
  - **Task:** name the trial. The model returns a registry number, a name or acronym, and at most 30 words on what it remembers of the results.
  - **Named:** a trial counts as named only when the returned registry number equals its own exactly. An eight-digit number cannot be guessed from a design.
  - **Timing:** sent after the freeze. Its answers enter no forecast.
- **No web search, checked.** At both vendors web search is a tool that a request must switch on ([OpenAI's web search guide](https://developers.openai.com/api/docs/guides/tools-web-search), [Google's page on grounding with Google Search](https://ai.google.dev/gemini-api/docs/google-search), read 4 Dec 2026). The test does not rest on that setting alone:
  - **Requests:** every logged request carries no tools. Plain model IDs only, no search variant of a model.
  - **Responses:** no stored response holds a search call, a source citation or grounding metadata.
  - **Billing:** one API key per vendor, used for nothing else. The vendor's usage record shows no search call for the run. For Google this is the complete record: its page says the response can omit searches the model ran but did not cite.
  - **Positive control:** ten questions about public events of November 2026, later than every model's release, each with an answer that cannot be guessed (a name or a number). Sent once per model through the same harness before its scored calls.
  - **If a check fails:** a search item in a response, a billed search or a correct control answer stops that model's run until the cause is found. The affected calls are repeated and the event is reported.

## 4. Arms

| Arm | Evidence block | Models |
|---|---|---|
| R | None | All three |
| T | The selected papers themselves: parsed full text, unprocessed, reference lists removed, in rank order until 200,000 tokens | GPT-5.1, 150 trials |
| DT | Paper cards with strength columns for exactly the papers shown in T | GPT-5.1, 150 trials |
| S | The card stack of section 5 without strength columns | GPT-5.1 |
| **D** | The card stack with strength columns | All three |
| P | S plus cards of up to ten pre-clinical papers, without strength columns | GPT-5.1 |
| PD | D plus the same pre-clinical cards, with strength columns | GPT-5.1 |
| G | D plus up to ten database rows on the target: human genetics from a dated release | GPT-5.1 |

- **T and DT on a subset.** 150 trials are drawn at random by a fixed seed before any forecast, from trials with at least five processed papers. T reads up to 200,000 tokens per trial, about 17 times a card arm. Contrasts S1 and S2 are reported on the subset with intervals.
- **Why T needs a limit.** GPT-5.1's context window is 400,000 tokens, of which up to 128,000 are output (OpenAI's model page, read 1 Dec). A median paper is about 23,000 tokens of parsed text (our estimate, no tokenizer run), so about 8 papers fill 200,000 tokens and leave room for the registry text and the reasoning.
- **Why DT exists.** D holds as many papers as the card budget allows and T about 8. DT is D cut to T's papers, so S1 compares like with like and S2 shows what the extra room buys.
- **Not run in this round:** cards from a paper's title and abstract alone, and a separate arm for papers that an earlier selection had set aside. Both were arms in the draft of 1 December.
- Assurance alone, without a model, is reported as a reference.

## 5. Paper set and the card stack

1. **Frozen paper set.** The papers for every trial are selected by code. The list, the code and the per-trial ranks are fixed by hash before any forecast. The selection rules are not published before the results. What can be stated now: the selection reads the registry protocol, the wording of the questions, the registration date and the date of the first public result. It reads no label and no result, and no model takes part. The number of papers differs by trial. The list of 2 Dec 2026 holds 51,108 papers; 37 of the 669 trials have none.
2. **Earlier papers on the trial's own drug** can be part of a trial's set. They fall under points 3 and 4 like every other paper, with a stricter check in point 4.
3. **Information date, per trial:** the earlier of the round's cut-off (31 Jan 2025, 31 Aug 2025, 31 May 2026) and the day before the trial's first public result. Every paper entered PubMed before it.
4. **No results of the trial itself.** Papers that carry one of the trial's registry IDs, name its acronym, are listed by the registry as its results, or match its drug, condition and enrolment are removed by code. Before the freeze, one model call per selected paper reads the paper's card and the registry entry, never the outcome, and may only remove. For papers on the trial's own drug the check is stricter: a paper is removed when the trial's registry ID or acronym appears anywhere in its record, and the model call compares design, condition, arms and enrolment with the registry entry and removes when in doubt.
5. **One card per selected paper,** in the paper's rank order, until the budget is full.

| Part of the card | Content |
|---|---|
| Header | Citation, date, and the reason the paper is on this trial's list |
| Method line | What was studied, how units were assigned, n, method rank, directness against this trial |
| Up to four result lines | First the results on the trial's own endpoint; otherwise the paper's main results; for papers without numbers, up to two finding sentences |
| Caution line | Dropout, analysis set, flags from our checks |

6. **Budget.** 12,000 tokens of cards, about 200 tokens a card; no fixed number of papers. The final figure is set from sizes measured on the development trials before the freeze. P and PD add cards of up to ten pre-clinical papers, G up to ten database rows. Registry-posted results of earlier trials are not in the stack, so that a gain can be credited to Claims data; they remain in the registry model of the combined forecast.
7. **Human against pre-clinical.** Arms T, DT, S, D and G hold papers on people only, by the system label of the record. Papers on animals or cells enter arms P and PD only.
8. **Card source.** The record from the extraction pipeline that won the Claims competition round of 25 November 2026, run on the paper's full text. Claims code turns the record into a compact form, one model call per trial and paper picks the lines to show, and Claims code runs the checks and computes the strength numbers. Papers processed after the freeze do not enter.
9. **Strength columns,** computed by Claims code and never by the forecaster:
   - the method labels with their vocabulary version, and the method's rank for causal inference, 1 to 5: randomised experiments; quasi-causal designs such as instrumental variables and difference-in-differences; regression designs; simple correlations and co-occurrence; single observations such as case studies;
   - directness: whether the system and population studied match the trial's;
   - sample size;
   - for every result with a z-value, the probability that the direction is right and the probability that a repeat of the same size is significant again, each with the name of the prior it rests on and a mark saying whether that prior was fitted to studies of this kind;
   - assurance at the target trial's planned enrolment, for results on the same endpoint.
10. **Labeller gate, on existing labels.** Before the freeze the method labeller must agree in at least 90% of cases with labels that already exist for papers in the frozen set:
    - randomised or not: the allocation field of the registry, for selected papers that PubMed links to a registered study;
    - people or not: the same registry link (people by construction), and CIViC evidence levels where a paper is in CIViC;
    - sample size: the registry's enrolment for the same papers, within 10%.
    One person then reads at most 30 cases: those where the labeller reports low confidence or disagrees with the reference. If the gate fails, the label and rank columns are dropped from every arm, arms P and PD tell human from other work by MeSH check tags, and this is reported as a deviation.

## 6. Measures and analysis

- **Primary measure: combined ROC AUC.** Within each question type, the AUC of the forecast against the official label, each question weighted by one over the number of questions of that type in its trial. The three AUCs are combined in proportion to the number of trials per type. Positive class: option a for Superiority and Endpoint; a significant difference in either direction (options a or b) for Comparative Effect, as the official scorer groups them.
- **Test.** Paired permutation by trial: the two arms' forecasts of a trial are swapped together, 10,000 permutations, two-sided. Interval: bootstrap over trials within rounds, 10,000 draws.
- **One test.** Arms R and D run five times each. H1 is tested once per model, on the forecasts averaged over the five runs. Pass is a difference above zero at p < 0.05.
- **Reported for every contrast and every question type:** AUC and the leaderboard's macro-F1 with intervals; unweighted question-level AUC; log loss after recalibrating each arm by logistic regression, cross-fitted in ten folds of trials; results by round, by phase, for trials with and without cards, and for trials with and without cards on their own drug.
- **Twin trials.** H1 is also reported with and without the trials whose stack holds a paper on a twin trial, meaning a parallel trial of the same drug in the same condition, flagged by code. This is a split of the same forecasts, not an arm.
- **Combined forecast.** Our registry-based model (v1), fitted only on questions dated before each round's cut-off, updated with R and with D by an update rule fixed on 18 November 2026 (weight 0.5). Reported: v1 alone, R alone, D alone, v1 with R, v1 with D.
- **Contamination.** Three checks. All are sensitivity analyses; none changes H1 or the six adjusted contrasts.
  - **Self-report:** results split by the model's recall answer; the primary test repeated without trials answered "specific".
  - **Margin:** the primary test repeated without the one-month margin.
  - **Masked identifier probe:** per model, the share of trials named, with an interval, and that share against the recall answer; the contrast of D against R for named and for not-named trials; the primary test repeated without named trials.
  - **How a named trial is read:** as a trial the model knows, not as a result it knows. Every result in the sample is dated more than one month after the stated cut-off.
  - **Why a second check:** in Fezzi 2026 (arXiv:2611.37981) four models said they recognised 89% to 99% of 675 trials, but returned the exact registry number for 43% to 69%.
  - **Probe wording, fixed:** "Below is registry information about a clinical trial. Its registry number and dates are removed. Use no tools. Identify this exact trial. Give your best candidate even if you are unsure; answer null only if you have none. Return JSON with three fields: `nct_id` (NCT followed by eight digits, or null), `name` (trial name, acronym or sponsor code, or null), `result_recalled` (at most 30 words on the trial's results as you remember them, or null)."
- **Exploratory, labelled as such:** gain against the share of cards dated after the model's cut-off; GPT-5.1 and Gemini pooled.

## 7. Power

Simulation of the test on the Superiority questions alone, with five runs per arm and a base AUC of 0.80 (300 draws per cell, so each figure is uncertain by about five points; the script is added to this folder). The ranges cover run noise between 10% and 30% of the forecast error, which is assumed and not yet measured. Five runs per arm is the setting of arms R and D, and so of H1.

| True gain in AUC | GPT-5.1, 509 trials | Gemini, 499 | GPT-5.4, 290 |
|---|---|---|---|
| 0.03 | 69 to 82% | 69 to 82% | 42 to 62% |
| 0.05 | 98 to 100% | 99% | 87 to 96% |

- **The combined measure has not been simulated.** It adds 158 trials for GPT-5.1 and 99 for GPT-5.4. Comparative Effect has 12 "difference" answers among 144 questions, so it adds noise more than information; its own result is descriptive.
- With no true gain the test gave a significant positive result in 2.0 to 2.8% of 1,000 draws; the nominal rate is 2.5%.
- **With one run per arm,** the same simulations on about 500 trials gave 83 to 100% power for a gain of 0.05 and 37 to 62% for a gain of 0.03.
- The secondary contrasts are probably smaller than 0.03 and their arms run once. They are not powered and are reported with intervals.

## 8. Blinding, stopping, deviations

- Forecast files hold no labels. The analysis script is written and tested on simulated forecasts and on the development set's format, frozen with the rest, and run once per model when all its calls for arms R and D are complete. No interim looks at H1.
- A decision to add runs to the arms that run once is taken after their first results and is recorded with its date and reason. It does not touch the test of H1.
- GPT-5.4 and Gemini may run at the same time as GPT-5.1. The GPT-5.4 result is read as confirmatory only if GPT-5.1 passes.
- One change is allowed after the freeze: removing a paper that leaks a trial's own results. The affected arms are then rerun for all trials, and both results are reported.
- A failed no-search check stops that model's run as described in section 3.
- Every other deviation is listed in the report with date and reason.
- If a model is withdrawn before its runs are complete, its test is reported as not run. GPT-5.1 shuts down on 1 Apr 2027; the Gemini preview has no date.

## 9. Before the freeze

1. The paper set processed in its fixed order, in full text. The stack uses what is processed by the freeze.
2. Cards and labels built for every processed paper and trial: compact lines by code, one model call per trial and paper, checks and strength numbers by code.
3. API keys, one per vendor and used for nothing else; the Inspect task; a ten-trial test of Gemini in batch mode, which also confirms that the log keeps every raw request and response.
4. Stack assembler, leak check, labeller gate, each tagged with a version.
5. Pilot on the development set: run noise, token counts, cost, failure rate, for the forecasts and for the probe. A person reads 30 stacks of labelled trials against their registry entries for leaks, without outcomes; these include stacks that hold cards on the trial's own drug.
6. The probe prompt and the ten control questions of the no-search check.
7. The analysis script.
8. Hashes of this note, the sample file, the paper list, the prompts, the control questions and the code, added to this folder.

## 10. What we will say

| Result | Statement |
|---|---|
| H1 passes on GPT-5.1 and GPT-5.4 | Evidence in Claims form improves frontier-model forecasts of trial results, with the size, the interval and the arms that carried it |
| H1 passes on GPT-5.1 only | The gain is shown on an older model and not confirmed on a current one |
| No significant difference | Equal accuracy with every number traceable; the interval gives the largest gain not ruled out |
| D is worse | The cards are shown as an audit, without forecasts |

S1 is reported with the token counts of both arms. S4 and S5 are reported as the test of our expectation on pre-clinical evidence, whatever their sign.

## 11. Open before the freeze

1. **Card budget:** 12,000 tokens. The pilot on the development set shows how many cards that holds, and the final figure is set from it.
2. **A fixed block of general rules for reading evidence,** drawn from meta-research papers, the same for every trial and in every card arm. Whether it is shown, and in what form, is open; the proposal is at most 1,500 tokens.
3. **The selection method behind the frozen paper set** can still change before the freeze. The list is fixed by hash at the freeze.
4. **An exploratory arm with tools** over the Claims index, cards and records, on the 115 Summer 2026 trials. If run, it is labelled exploratory. The no-search checks of section 3 apply to every other arm.
5. **Which model builds the cards at scale.**
6. **Which prior each kind of result gets** for the two probabilities in section 5, point 9.
7. **Freeze date:** planned for Monday 7 December 2026.

## Not covered here

- **Prospective check.** Forecasts in arms R and D for the Fall 2026 pool (answers on 7 Jan 2027) and Winter 2027 (7 Mar), stored before the answers and scored by the same measure. The 40 development trials are left out. Reported separately.
- Testbed B (replication outcomes).

## Limits

- An earlier evidence pipeline of ours was developed and back-tested on the Summer 2026 round with the registry model, so 115 of the 669 trials are not untouched by earlier design choices. Results are reported by round.
- Training cut-offs are the vendors' statements; Gemini's is inherited from an earlier model.
- An open copy was found for 37,891 of the 51,108 selected papers. Only what is processed by the freeze enters the cards, and how much that is depends on throughput that has not been measured.
- The card builder has not run at scale; its error rate comes from a small card test.
- The probe's named share is a lower bound: a model can know a trial without returning its number (Fezzi 2026).
- The no-search checks cover web access only. What a model's weights hold after its stated cut-off is addressed by the one-month margin, the recall answer and the probe.

## Code and logs

The counting and power scripts, the forecasting harness, the analysis script, the frozen hashes and the run logs are added to this folder as they are fixed.

## Changes since the draft of 1 December 2026

| Draft of 1 December | This draft | Why |
|---|---|---|
| A dossier of bare result rows in the rank order of their paper, 6,000 tokens | One card per paper with a method line, result lines and cautions, 12,000 tokens | A result row says little without its study |
| Ten arms, eight secondary contrasts | Eight arms, six contrasts | The two dropped arms need processing that competes with the main queue |
| Five runs in every arm | Five runs of arms R and D, which decide H1 in one test; one run of every other arm | Power for a small gain where it is tested, cost elsewhere |
| T and DT on all trials | T and DT on a random subset of 150 trials | T reads about 17 times the tokens of a card arm |
| Papers set aside by the main selection shown in a separate arm | Earlier papers on the trial's own drug are part of the set, with a stricter own-result check and reported as a split | They are the most direct evidence, and the date and own-result rules apply to them |
| Replication probability for randomised comparisons only | Two probabilities for every result with a z-value, each naming its prior | The card carries the study design, so the probabilities can be read against it |
| At most 50 cases of the labeller read by a person | At most 30 | The manual check is kept small; the gate rests on existing labels |
| Contamination checked by the model's own recall answer and the margin | A masked identifier probe added as a third check | In Fezzi 2026, self-reported recognition was uninformative |
| "No tools" as a setting | Four checks that no model searched the web | Neither vendor states outright that a model never searches without the tool |
