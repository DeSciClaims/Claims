# Analysis Plan: Does Structured Evidence Improve Forecasts of Clinical Trial Results? 


**Abstract.** We are conducting a controlled experiment to test whether Claims data improves the ability of an LLM to forecast clinical trial results. Our approach utilizes the CT Open challenge - an open-access, uncontaminated, live platform for clinical trial outcome predictions (Wang et al. 2026). The LLMs we use for forecasting have training cutoff dates before the results of the evaluated trials were publicly communicated anywhere, according to CT Open, and operate without tools or internet access. As a baseline, the models predict outcomes based entirely on the trial registration text and their memory. We are accounting for the stochastic nature of LLMs by repeating the prediction prompt for each trial five times and averaging the responses for the main treatment and control arms. We test whether giving the LLM access to Claims data improves predictive accuracy. The Claims data consists of pre-selected, structured, machine-readable evidence extracted from openly accessible academic articles that our algorithm judged to be relevant for each trial. We include the abstracts for articles whose full text was not available.  The selection of articles, our code, and this analysis plan are frozen, hashed, and time-stamped before we run the experiment. 

## 1. Background

- **CT Open** is an open benchmark and live competition for forecasting the results of clinical trials (Wang et al. 2026, [arXiv:2604.16742](https://arxiv.org/abs/2604.16742), https://ct-open.net). Each round has a cut-off date and a set of questions about trials registered at ClinicalTrials.gov. Answers are taken from the public results that appear after the cut-off.
- **Three question types.** Endpoint: was the endpoint met? Superiority: did one arm achieve a statistically significant improvement over another on this outcome? Comparative Effect: was one arm significantly worse than the other, or was there no significant difference (three options)? The leaderboard reports macro-F1 and balanced accuracy for each type.
- **Claims** is subnet 111 on Bittensor. Extraction pipelines compete in weekly rounds to turn scientific papers into structured records of claims and their evidence: study design, groups, outcomes and results. This test asks whether such records, shown to a model as one card per paper, improve its forecasts.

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

- **H1, confirmatory.** For a forecaster that cannot know the outcome, adding the Claims evidence block (arm D) to the registry text (arm R) raises the combined ROC AUC over all CT Open questions. The evidence block holds paper cards with strength columns and, for papers whose full text was not available, the title and abstract.
- **Order of tests.** First GPT-5.1. GPT-5.4 is tested only if GPT-5.1 passes. Each test is two-sided at 5%; the fixed order needs no correction.
- **Replication.** Gemini 3.1 Pro preview, arms R and D. It counts as replicated if the difference is positive at two-sided p < 0.05.
- **Secondary, GPT-5.1 only.** Seven contrasts, adjusted together by Holm's method. A contrast is called supported only at an adjusted p < 0.05. S3 belongs to the first pass. The others are frozen and run after H1 is known and are reported as run later.

| | Contrast | Question | Expectation | Pass |
|---|---|---|---|---|
| S1 | DT against T | On the same papers, do Claims cards match or beat the full text? | Open | Second |
| S2 | D against DT | Does the wider set of papers that cards make room for add? | Open | Second |
| S3 | D against S | Do the strength columns add? | Positive | First |
| S4 | P against S | Does pre-clinical evidence without strength columns hurt? | Negative. Wang et al. 2026 report that retrieved pre-clinical evidence degraded their baseline model on a validation set | Second |
| S5 | PD against D | Is pre-clinical evidence with strength columns at least harmless? | Zero or positive | Second |
| S6 | G against D | Does database evidence on the target add? | Open | Second |
| S7 | RM against R | Does a short block of meta-research findings add, without any trial-specific evidence? | Open | Second |

- **One control outside that family.** Arm RN is arm R with the output form of the evidence arms (section 5). It runs once on GPT-5.1 in the first pass and shows what the output form does on its own. No test, and no part of H1.

## 4. Sample

- **Source.** Every question with an official answer in CT Open Winter 2025, Summer 2025 and Summer 2026: 1,805 questions on 669 trials. Superiority 1,379 questions on 511 trials, Endpoint 282 on 136, Comparative Effect 144 on 86; 62 trials have more than one type.
- **Clean rule.** A trial belongs to a model's sample if its first public result is dated more than one month after the model's stated training cut-off. One trial has no date and is left out.

| Model | Stated cut-off | Trials | Questions | Superiority, Endpoint, Comparative Effect trials |
|---|---|---:|---:|---|
| GPT-5.1 | 30 Sep 2024 | 667 | 1,802 | 509, 136, 86 |
| Gemini 3.1 Pro preview | Jan 2025, inherited from Gemini 3 Pro; taken as 31 Jan | 654 | 1,778 | 499, 134, 84 |
| GPT-5.4 | 31 Aug 2025 | 389 | 1,227 | 290, 88, 53 |

- **No other exclusions.** A trial for which no evidence is found stays in.
- **Development set.** 40 trials drawn at random (seed 20261201) from the Fall 2026 pool of 3,869 trials. Their answers are due on 7 Jan 2027, so nothing can be tuned to an outcome. Every pilot and every change to prompts or settings used these trials only.
- **No forecast is requested for a labelled trial before the freeze.** The script enforces this: the text of a test trial is handed to a forecasting model only when the freeze manifest exists and every hash in it matches. One step did read labelled trials before the freeze: the own-results check of section 7 sent each trial's registry entry and one paper at a time to a model that is not a forecaster. It saw no outcome, no question and no answer, and it could only remove a paper.

## 5. Forecaster

- **How requests are sent.** A script built on [Inspect AI](https://inspect.aisi.org.uk), version 0.3.295. No agent and no tools. One trial per request. Requests go through [OpenRouter](https://openrouter.ai) with the provider fixed to the model's maker and fallbacks off, on the maker's flex processing tier. Reasoning effort `high`. Output as JSON by schema. Sampling at defaults.
- **Models.** `openai/gpt-5.1`, `google/gemini-3.1-pro-preview` and `openai/gpt-5.4`. OpenRouter's own record of each call names the dated snapshot that answered. In the pilots these were `gpt-5.1-20251113`, `gemini-3.1-pro-preview-20260219` and `gpt-5.4-20260305`. The snapshot of every scored call is reported.
- **Registry input.** From the trial's ClinicalTrials.gov record: title, sponsor, phase, conditions, eligibility criteria and arms; for each question the outcome measure, its time frame, whether it is primary or secondary, and the answer options, each in a field of its own. The registry number and all dates are removed, so the prompt holds no date at all. Enrolment and status are not shown.
- **Prompt.** One prompt for arm R and one for the arms with an evidence block. They differ in the evidence block, in one paragraph on how to read it, and in the output (next two points). Both are fixed by hash at the freeze.
- **Output.** Per question a probability for each option, between 0.02 and 0.98; a recall answer (does the model remember results of this trial: none, vague or specific) and a knows-drug answer; 50 words of reasoning.
- **Named evidence.** In every arm with an evidence block the model lists per question, before its probability, the results in the block that it relies on most, at most five. A result of a card is given as paper number and result ID, an abstract as its paper number. The list is empty if nothing bears on the question. Arm R has no evidence block and keeps the plain output. The lists enter no forecast and no test.
- **Runs.** Five separate runs for arms R and D, in turn, and one for every other arm. The five runs are averaged per question on the log-odds scale.
- **Failures.** A reply that is not valid, or that leaves out a question, is requested again with the identical request, at most twice. After that the question counts as 0.5 in that run, and the number of such questions is reported.
- **Masked identifier probe.** One extra request per trial and model, once, with the same settings and no tools.
  - **Input:** the registry input of arm R, without the answer options and without an evidence block.
  - **Task:** name the trial. The model returns a registry number, a name or acronym, and at most 30 words on what it remembers of the results.
  - **Named:** a trial counts as named only when the returned registry number equals its own exactly. An eight-digit number cannot be guessed from a design.
  - **Timing:** sent after the freeze. Its answers enter no forecast.
  - **Wording, fixed:** "Below is registry information about a clinical trial. Its registry number and dates are removed. Use no tools. Identify this exact trial. Give your best candidate even if you are unsure; answer null only if you have none. Return JSON with three fields: `nct_id` (NCT followed by eight digits, or null), `name` (trial name, acronym or sponsor code, or null), `result_recalled` (at most 30 words on the trial's results as you remember them, or null)."
- **No web search, checked.** At OpenRouter web search has to be switched on in the request: by a search variant of the model ID, by a web plugin or by a search tool ([OpenRouter's page on web search](https://openrouter.ai/docs/features/web-search), read 8 Dec 2026). The test does not rest on that setting alone:
  - **Requests:** every logged request carries no tools and no plugins, and the model ID has no search variant.
  - **Responses:** no logged response holds a search call, a source citation or an annotation.
  - **Records:** one API key for the pilot and one for the scored runs, each used for nothing else. OpenRouter's own record of every call is fetched and kept: the provider, the maker's response ID, the time and the charge. No search charge may appear.
  - **Positive control:** ten questions about public events of November 2026, later than every model's release, each with an answer that cannot be guessed. Sent once per model through the same script before its scored requests.
  - **If a check fails:** a search item in a response, a search charge or a correct control answer stops that model's run until the cause is found. The affected requests are repeated and the event is reported.

## 6. Arms

| Arm | Evidence block | Models | Pass |
|---|---|---|---|
| R | None | All three | First |
| **D** | Cards with strength columns, and abstracts of papers whose full text was not available | All three | First |
| S | The same papers as D, without strength columns | GPT-5.1 | First |
| RN | None. The output names evidence, as in arms D and S | GPT-5.1, one run | First |
| RM | The meta-research block only | GPT-5.1 | Second |
| P | S plus cards of up to ten pre-clinical papers, without strength columns | GPT-5.1 | Second |
| PD | D plus the same pre-clinical cards, with strength columns | GPT-5.1 | Second |
| G | D plus up to ten database rows on the target: human genetics from a dated release | GPT-5.1 | Second |
| T | The selected papers themselves: parsed full text in rank order until 700,000 characters | GPT-5.1, 150 trials | Second |
| DT | Cards for exactly the papers shown in T | GPT-5.1, 150 trials | Second |

- **Two freezes.** The first freeze fixes arms R, D, S and RN. The second fixes the other arms, whose wording is fixed here. They need material that is not ready at the first freeze: cards of pre-clinical papers, the meta-research block and the parsed full text.
- **Meta-research block.** At most 6,000 characters of findings on how well different kinds of evidence predict trial outcomes, distilled once from papers on that question. Each statement carries the date of its source and is shown to a trial only if that date is before the trial's information date. In the second pass it is also added to arms P, PD and G. Arms D and S of the first pass do not hold it.
- **T and DT on a subset.** 150 trials are drawn at random by a fixed seed before any forecast of the second pass, from trials with at least five processed papers. DT is D cut to T's papers, so S1 compares like with like and S2 shows what the extra room buys.

## 7. Paper set and the evidence block

1. **Frozen paper set.** The papers for every trial are selected by code, with one selection method. The list and the per-trial ranks are fixed by hash before any forecast. The selection rules are not published. What can be stated: the selection reads the registry protocol, the wording of the questions, the registration date and the date of the first public result. It reads no answer and no result, and no model takes part. The number of papers differs by trial. The list holds 51,108 papers in 78,535 pairs of trial and paper; 37 of the 669 trials have none.
2. **Earlier papers on the trial's own drug** can be part of a trial's set. They fall under points 3 and 4 like every other paper, with a stricter check in point 4.
3. **Information date, per trial:** the earlier of the round's cut-off (31 Jan 2025, 31 Aug 2025, 31 May 2026) and the day before the trial's first public result. Every paper entered PubMed before it. The step that builds a trial's block asserts this again.
4. **No results of the trial itself.** Four layers:
   - **By code, at selection.** Papers that carry one of the trial's registry numbers, name its acronym, are listed by the registry as its results, or match its drug, condition and enrolment are removed.
   - **By code, when the block is built.** The trial's registry numbers are searched in the paper's card, its extraction record, its abstract and PubMed's list of linked registry entries. For papers on the trial's own drug the acronym and trial names are searched as well. A hit removes the paper in every arm and is logged. This removed 185 pairs.
   - **By a model, before the freeze.** One request per pair that would enter a block. The model reads the registry entry and the paper (title, abstract, and the study and groups part of the card), never an outcome or a question. The paper is removed when the model says it reports this trial, and for a paper on the trial's own drug also when the model is unsure. The model is GPT-5.4 mini, which is not a forecaster in this test. Of 22,788 pairs it flagged 35, in 30 trials.
   - **By reading.** One person decided on the 35 flagged pairs and on 30 kept pairs on the trial's own drug, drawn by seed, with a pre-reading by a second language model that is not a forecaster in this test (Claude). The model check had erred on the side of removing: after the reading 34 of the flagged pairs were put back and 1 stays removed. The same reader went through the 380 kept pairs closest to a results paper: papers on the trial's drug and condition, indexed as trial reports, that appeared after the trial's primary completion. None of the 410 kept pairs read is from its trial. Two of them, papers on a sister trial by the same group, were removed by hand to leave no doubt. Independently, none of the 513 papers that ClinicalTrials.gov links to a test trial as its results or as derived from it stands in that trial's block.
5. **What a paper looks like in the block.** A paper with a card appears as its card in full: the study, the groups, the outcomes, the points in time and the analysis sets, and one line per result with the values of each group, the effect and test as the paper prints them, the direction, and the paper's verdict on significance. A paper without a card appears as its title and abstract. Every paper has a header with its year, why it is on the list (this trial's drug, the same target, the same drug class, the same condition) and its title.
6. **Where cards come from.** The record of each paper comes from the extraction pipeline that won the Claims competition round of 25 November 2026, run on the paper's full text. The procedure that turns a record into a card is fixed, with its code and prompts. It is not published. Only cards built by the freeze enter: 13,925.
7. **Papers without a card** enter as title and abstract, as PubMed holds them. Among the listed papers near the top of a trial's list, about two thirds of these have no open full text; for most of the others an open full text exists but could not be fetched or processed. A few papers with a processed full text have no card and also enter as abstracts.
8. **Order and cap.** A trial's listed papers on people, in the frozen rank order, until 350,000 characters of evidence. The block ends at the first paper that does not fit whole. The block is packed once per trial, on the text of arm D; arm S shows the same papers. A block at the cap has roughly 115,000 to 135,000 tokens, depending on the model.
9. **What the blocks hold.** 630 of the 669 trials have evidence. For 459 of them the cap cuts the list; such a block holds 36 papers at the median. The median trial with evidence sees 22 cards and 11 abstracts. Of the 20,551 items in all blocks, 63% are cards and 37% abstracts.
10. **Human against pre-clinical.** Arms D, S, G, T and DT hold papers on people only. Papers on animals or cells enter arms P and PD only.
11. **What stays out.** Registry-posted results of earlier trials are not in the block, so that a gain can be credited to Claims data. They remain in the registry model of the combined forecast (section 8).
12. **Strength columns,** computed by code and never by the forecaster. Arm S shows the cards without them:
    - the method of the study and its rank for causal inference, 1 to 5: randomised experiments; quasi-causal designs such as instrumental variables and difference-in-differences; regression designs; simple correlations and co-occurrence; single observations such as case studies;
    - nine short labels that describe how the result was produced;
    - a standardised effect size (Hedges' g) where the result allows one;
    - the replication probability, for every result with a p-value or a test statistic: how likely a repeat of the same size is significant in the same direction, by the method of van Zwet and Goodman (2022). The method was fitted to randomised trials in Cochrane reviews, so the value is marked as approximate when the result is not a randomised comparison in people. A second number from the same model gives the probability that the direction of the result is right.
    Sample sizes are part of a result as the paper prints it and are shown in every arm.
13. **Check of the method labels, on existing labels.** The label "randomised or not" on a card must agree in at least 90% of cases with the allocation field of ClinicalTrials.gov, for cards whose paper names exactly one registry number. Result: 92.6% of 2,799 cards agree (95% interval 91.5% to 93.5%), so the columns stay. One person read 30 of the disagreements. Reported beside it: the card's sample size is within 10% of the registry's enrolment on 71% of 2,387 cards; a paper may report part of a trial, and sample size is not a strength column. A second check, against [CIViC](https://civicdb.org) evidence levels, needs cards of CIViC papers that do not exist yet. It is reported as run later.

## 8. Measures and analysis

- **Primary measure: combined ROC AUC.** Within each question type, the AUC of the forecast against the official answer, each question weighted by one over the number of questions of that type in its trial. The three AUCs are combined in proportion to the number of trials per type. Positive class: option a for Superiority and Endpoint; a significant difference in either direction (options a or b) for Comparative Effect, as the official scorer groups them. The three probabilities are rescaled to sum to one, and the first two are added.
- **Test.** Paired permutation by trial: the two arms' forecasts of a trial are swapped together, 10,000 permutations, two-sided, seed 20261207. Interval: bootstrap over trials within rounds, 2,000 samples.
- **One test.** H1 is tested once per model, at p < 0.05, on the forecasts averaged over the five runs, when all ten runs of the model are complete.
- **Reported for every contrast and every question type:** AUC and the leaderboard's macro-F1 and balanced accuracy with intervals; log loss after recalibration; results by round and by phase. Splits of the same forecasts: trials whose list the cap cut against those shown whole, trials with and without cards, trials with and without cards on their own drug, and trials above and below the median share of abstracts in their block.
- **Definitions of the reported measures.** None decides H1.
  - **Leaderboard answer from five runs.** Two options: option a when the forecast averaged over the runs is above 0.5. Comparative Effect: each run's three probabilities are rescaled to sum to one and averaged; the answer is "a difference" unless option c has the largest mean.
  - **Recalibrated log loss.** Intercept and slope on the log-odds, fitted within a question type on the trials of four folds and applied to the fifth; five folds dealt by seed.
  - **Intervals.** Bootstrap over trials within rounds, 2,000 samples, with a seed of their own (20261208).
- **Named evidence, reported:** the share of answers that name evidence, the share of named entries that exist in the block, how many are result lines of cards and how many are abstracts, and where in the block the named papers sit.
- **Output-form control.** The one run of arm RN is compared with each single run of arm R: the AUC of each, the mean difference with a bootstrap interval, and the spread among the five plain runs.
- **Combined forecast.** A registry-only model of ours gives a second forecast: the average of a logistic regression and a random forest on ClinicalTrials.gov fields and text embeddings, built after the non-LLM baselines of Wang et al. 2026 and fitted only on questions dated before each round's cut-off. It is updated with the model's forecast on the log-odds scale: registry log-odds plus 0.5 times the difference between the model's log-odds and the model's mean log-odds for that question type in the round. The rule and the weight were fixed on 18 November 2026; weights of 0.25, 0.75 and 1 are reported beside it. The rule was fixed for Superiority and Endpoint; applying it to Comparative Effect is an extension and is marked as one.
- **Contamination.** Two sensitivity analyses; neither changes H1.
  - **Self-report:** results split by the model's recall answer; the primary test repeated without trials answered "specific". A trial counts as "specific" when any reply of the two arms says so, otherwise as "vague" when at least half of the replies say vague, otherwise as "none".
  - **Masked identifier probe:** per model, the share of trials named, with an interval; the contrast of D against R for named and for not-named trials; the primary test repeated without named trials.
  - **How a named trial is read:** as a trial the model knows, not as a result it knows. Every result in the sample is dated more than one month after the stated cut-off.
  - **Why the probe:** in Fezzi 2026, four models said they recognised 89% to 99% of 675 trials, but returned the exact registry number for 43% to 69%.

## 9. Power

Simulation of the test on the Superiority questions alone, with five runs per arm and a base AUC of 0.80 (300 draws per cell, so each figure is uncertain by about five points). The ranges cover run noise between 10% and 30% of the forecast error.

| True gain in AUC | GPT-5.1, 509 trials | Gemini, 499 | GPT-5.4, 290 |
|---|---|---|---|
| 0.03 | 69 to 82% | 69 to 82% | 42 to 62% |
| 0.05 | 98 to 100% | 99% | 87 to 96% |

- **The combined measure has not been simulated.** It adds 158 trials for GPT-5.1 and 99 for GPT-5.4. Comparative Effect has 12 "difference" answers among 144 questions, so it adds noise more than information; its own result is descriptive.
- With no true gain the test gave a significant positive result in 2.0 to 2.8% of 1,000 draws; the nominal rate is 2.5%.
- The secondary contrasts are probably smaller than 0.03 and their arms run once. They are not powered and are reported with intervals.

## 10. Blinding, stopping, deviations

- Forecast files hold no answers. The analysis script is the only code that reads answers. It is tested on simulated forecasts, frozen with the rest, and run once per model when all its runs of arms R and D are complete. No interim looks at H1.
- GPT-5.4 and Gemini may run at the same time as GPT-5.1. The GPT-5.4 result is read as confirmatory only if GPT-5.1 passes.
- The second-pass arms are frozen and run after H1 is known. This is stated with their results.
- One change is allowed after a freeze: removing a paper that leaks a trial's own results. The affected arms are then rerun for all trials, and both results are reported.
- **Any other run on the test trials after the first result is exploratory.** It is made under a new manifest and is reported as run later. A change that was tuned on the answers of the test trials ends their use for a confirmatory test.
- A failed no-search check stops that model's run as described in section 5.
- Every other deviation is listed in the report with date and reason.
- If a model is withdrawn before its runs are complete, its test is reported as not run. GPT-5.1 shuts down on 1 Apr 2027; the Gemini preview has no date.

## 11. Freeze and how it can be verified

1. **Freeze manifest.** One file lists the SHA-256 hash of every frozen item: this plan, the list of questions, the trial text without answers, the paper list with its ranks, the link from papers to cards, the evidence block of every trial in both renderings, the lists of removed papers with the verdicts of the own-results check, the prompts, the control questions, the scripts for forecasting, checking and analysis, the settings and the package versions. Items that are not published appear in the manifest by name and hash.
2. **Independent timestamp, before the first scored request.** A commit date can be set by whoever commits, so the repository alone is weak evidence. The manifest therefore gets a proof from [OpenTimestamps](https://opentimestamps.org), which anchors its hash in the Bitcoin blockchain and can be checked by anyone. The manifest and the proof are in this folder.
3. **Requests tied to the manifest.** The manifest's hash is written into every log of a scored run. The API key for scored runs is created after the freeze, so OpenRouter's record of that key shows that no scored request came earlier. The record of each call holds the maker's own response ID and time.
4. **Forecasts frozen before they are scored.** When a model's requests are complete, the hash of its forecast files is timestamped in the same way, before the analysis script runs on them. The script is deterministic, so anyone can rerun it on the published forecast files and must obtain the reported numbers.
5. **The second freeze** has a manifest and a proof of its own, made before the first request of a second-pass arm.
6. **Changes after a freeze** produce a new manifest with its own timestamp and are listed as deviations.
7. **What this cannot show.** No procedure lets an outsider verify that no forecast was requested before the freeze with another key. The part of this study that cannot be tuned to outcomes is the prospective check: forecasts for the Fall 2026 and Winter 2027 pools are hashed and timestamped before CT Open releases their answers (7 Jan and 7 Mar 2027).

## 12. What was run before the freeze

- **On the 40 development trials,** whose answers do not exist yet: the route and its checks; arms R and D five times and arm S once on GPT-5.1; two trial designs (a block of the first five papers only, and the output that names evidence), judged by how far they move the forecasts and not by accuracy; the control questions; the probe; a check on ten trials that Gemini 3.1 Pro and GPT-5.4 answer through the same script, for the forecasts and for the probe; and one run of arms R and D with all questions of each trial, to set the output limit of a request.
- **On the test trials, without outcomes, questions or answers:** the own-results check by GPT-5.4 mini and its pre-reading (section 7, point 4), and the check of the method labels against the registry (section 7, point 13).
- **Not run:** any forecast for a test trial, in any arm, on any model.

## 13. Interpretation 

We interpret the results of our experiment as likely understating the potential value of structured, machine-readable scientific evidence to improve clinical trial forecasts for three reasons: First, the selection of articles for this experiment is limited and follows a simple algorithm that can be improved upon. Second, the LLMs in this experiment get a fixed, capped set of evidence and no retrieval, to rule out contamination of the model's prediction. Third, we have not used ontologies or other mechanisms to link evidence systematically across papers. All of the above are planned for production versions of our data and product. 

| Result                           | Statement                                                                                                                                                                                             |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| H1 passes on GPT-5.1 and GPT-5.4 | Claims cards, with abstracts of papers whose full text was not available, improve frontier-model forecasts of trial results, with the size, the interval and the share of the evidence that was cards |
| H1 passes on GPT-5.1 only        | The gain is shown on an older model and not confirmed on a current one                                                                                                                                |
| No significant difference        | Equal accuracy with every number traceable; the interval gives the largest gain not ruled out                                                                                                         |
| D is worse                       | The cards are shown as an audit, without forecasts                                                                                                                                                    |

## Not covered here

- **Prospective check.** Forecasts in arms R and D for the Fall 2026 pool (answers on 7 Jan 2027) and Winter 2027 (7 Mar), stored and timestamped before the answers and scored by the same measure. The 40 development trials are left out. Reported separately.

## Limits

- An earlier evidence pipeline of ours was developed and back-tested on the Summer 2026 round with the registry model, so 115 of the 669 trials are not untouched by earlier design choices. Results are reported by round.
- Training cut-offs are the vendors' statements; Gemini's is inherited from an earlier model.
- The registry text is the trial's current record, not the record as it stood at the cut-off. The fields shown rarely change after results, and enrolment, status and dates are not shown. Fezzi 2026 finds that, apart from enrolment, edits made after the outcome carry little information for a model.
- The cap cuts the list of most trials. What lies beyond it is not tested in the first pass.
- A gain of D over R cannot be credited to cards alone: 37% of the papers in the blocks are abstracts. Results are reported by the share of abstracts in a trial's block.
- Arm D differs from arm R in two things: the evidence block and an output that names the results relied on. The one run of arm RN measures the output form on its own, but only coarsely: it can show a large effect, not rule out a small one.
- The selection took some phrases and grant numbers in the registry's lists of secondary IDs for registry numbers and so removed papers that are not the trial's own (77 phrases on 72 trials). This costs evidence and leaks nothing.
- The card procedure ran at this scale for the first time for this test; its error rate comes from small tests against hand-coded results.
- The check of the method labels covers the cards whose paper names one registry number, about a fifth of all cards, and one label.
- The probe's named share is a lower bound: a model can know a trial without returning its number (Fezzi 2026).
- The no-search checks cover web access only. What a model's weights hold after its stated cut-off is addressed by the one-month margin, the recall answer and the probe.

## Code and logs

At the first freeze this folder holds this plan, the list of questions, the freeze manifest and its timestamp proof. The prompts, the forecasting script, the checks and the analysis script are fixed by hash in the manifest and are added to this folder with the results, together with the logs of the scored runs and the forecast files. The selection rules and the card procedure stay unpublished; their outputs are fixed by hash.

## Changes since the previous public draft (draft 3, 6 December 2026)

| Draft 3 | This version |
|---|---|
| A stack of short cards, provisionally 12,000 tokens | Cards in full in rank order until 350,000 characters |
| Papers without an open full text enter as cards built from title and abstract | Every listed paper without a card enters as its title and abstract; H1 names these "papers whose full text was not available" |
| Each vendor's own interface in batch mode; stored responses off | One script through OpenRouter, provider fixed to the maker, flex tier |
| No-search check on each vendor's usage record | OpenRouter's record of every call on a dedicated key, with the maker's response ID |
| Every arm states the round's cut-off as the forecast date | The prompt holds no date |
| Eight arms in one freeze, six secondary contrasts | Four arms in a first freeze; six in a second, after H1 is known; seven contrasts |
| Meta-research papers open | One dated block of findings, in an arm of its own (RM) and in the second-pass arms |
| The arms differ only in the evidence block and one paragraph | Arms with an evidence block also name the results they rely on; arm RN controls for that output form |
| Strength columns include directness and assurance; assurance alone reported as a reference | Both dropped: they depend on the target trial and are not on a card |
| The label check lists three labels | It rests on "randomised or not"; sample size is reported beside it; the CIViC part is run later |
| One person reads 30 stacks | One person decided on the pairs the model check flagged and on 30 kept pairs; a second model pre-read these and 380 more |
| "No labelled trial is sent to a model, in any arm, before the freeze" | "No forecast is requested for a labelled trial before the freeze"; the own-results check read registry entries of labelled trials, as point 4 of section 7 already said |
| Bootstrap of 10,000 draws; recalibration in ten folds | 2,000 samples; five folds |
| Missing runs are left out of the average | A question without a valid reply counts as 0.5 in that run |
| The primary test repeated without the one-month margin | Dropped. For GPT-5.1 the margin excludes no trial; for Gemini it excludes 9 and for GPT-5.4 74 |
| An unweighted question-level AUC | Dropped |
| H1 with and without twin trials | Dropped; trials with a paper on a sister trial in their block are not flagged |
| Two exploratory analyses (cards dated after the cut-off; GPT-5.1 and Gemini pooled) | Dropped from the plan |
| T limited to 200,000 tokens | 700,000 characters; all caps are counted in characters, so that no tokeniser is needed |
| Freeze verified by OpenTimestamps and a registration at OSF | OpenTimestamps proof of the manifest; manifest and proof in this folder; no OSF registration |
| A decision to add runs to single-run arms after their first results | Every run after the first result is exploratory |

## Status

**Plan for the first freeze. No forecast has been requested for a trial of the test set.** The plan is published before any scored forecast, so that the test cannot be shaped by its results. The freeze manifest and its timestamp proof in this folder fix the plan and everything a scored run reads. Pilots ran on 40 development trials whose answers do not exist yet; the plan says what else was run before the freeze.
 
## References

- Fezzi C. (2026). Leakage, recall and the limits of temporal holdouts: auditing LLM forecasts of Phase 3 cancer trial completion. [arXiv:2611.37981](https://arxiv.org/abs/2611.37981).
- van Zwet E. W., Goodman S. N. (2022). How large should the next study be? Predictive power and sample size requirements for replication studies. Statistics in Medicine 41(16), 3090-3101. [doi:10.1002/sim.9406](https://doi.org/10.1002/sim.9406).
- Wang J. et al. (2026). CT Open: an open-access, uncontaminated, live platform for the open challenge of clinical trial outcome prediction. [arXiv:2604.16742](https://arxiv.org/abs/2604.16742).
