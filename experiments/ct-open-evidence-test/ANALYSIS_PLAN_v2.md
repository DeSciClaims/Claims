# Analysis Plan, Version 2: Does Structured Evidence Improve Forecasts of Clinical Trial Results?

**Abstract.** This is the second version of the plan for our controlled experiment on whether Claims data improves the ability of an LLM to forecast clinical trial results on the CT Open challenge (Wang et al. 2026). The first run, under version 1 of this plan, found no gain: on GPT-5.1 the Claims evidence block did not change the combined ROC AUC against registry text alone (0.780 against 0.784, difference -0.004, 95% interval -0.025 to +0.018, p = 0.73, 667 trials). We changed the experiment based on what we learned from that run, and this version fixes every change before the second run. The changes are: an open-weight model takes the place of the proprietary replication model reflecting customer preferences; every trial gets two new cards, written by code, on the human genetic evidence and the mouse-model evidence for the drug's target, which say plainly when no such evidence exists; the evidence block shows only the strong results of the listed papers; and the selection of papers was revised. The prompt is unchanged apart from the description of the new block. Gemma 4 31B is tested first, and GPT-5.1 only if the test on Gemma shows a gain. The selection of articles, our code, the evidence blocks and this plan are frozen, hashed and time-stamped before the second run.

## 1. Background

- **CT Open** is an open benchmark and live competition for forecasting the results of clinical trials (Wang et al. 2026, [arXiv:2604.16742](https://arxiv.org/abs/2604.16742), https://ct-open.net). Each round has a cut-off date and a set of questions about trials registered at ClinicalTrials.gov. Answers are taken from the public results that appear after the cut-off.
- **Three question types.** Endpoint: was the endpoint met? Superiority: did one arm achieve a statistically significant improvement over another on this outcome? Comparative Effect: was one arm significantly worse than the other, or was there no significant difference (three options)?
- **Claims** is subnet 111 on Bittensor. Extraction pipelines compete in weekly rounds to turn scientific papers into structured records of claims and their evidence: study design, groups, outcomes and results. This test asks whether such records, shown to a model, improve its forecasts.
- **Version 1** of this plan is [`ANALYSIS_PLAN.md`](ANALYSIS_PLAN.md) in this folder, frozen on 8 December 2026 (manifest SHA-256 `a2002a4b...e610`). It stays as published. This version repeats what still holds, so that it can be read on its own.

## 2. What the first run found, and what we changed

**The first run.** Arms R (registry text) and D (registry text plus the evidence block: paper cards with strength columns, and abstracts where no full text was available), five runs each on GPT-5.1, 667 trials and 1,802 questions.

|                                   | Result                                                                                                                                                                                                                                                                    |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| H1, D against R, combined ROC AUC | 0.7798 against 0.7835: difference -0.0037, 95% interval -0.0254 to +0.0178, two-sided p = 0.727. Not confirmed                                                                                                                                                            |
| Order of tests                    | GPT-5.4 is tested only if GPT-5.1 passes, so its test was not run                                                                                                                                                                                                         |
| Replication on Gemini 3.1 Pro     | Put on hold after the result of GPT-5.1 and not run. This is a deviation from version 1                                                                                                                                                                                   |
| Other deviations                  | One API key was used where version 1 names two. The field that says whether an outcome is primary or secondary was empty for every trial in every arm, through a defect in the export. Two connection drops stalled two runs; the open requests were sent again unchanged |

**What we looked at afterwards.** Everything in this paragraph is exploratory: it was examined after the result was known, with many looks and no correction. Before any new look at the answers, the 667 trials were divided at random within rounds into an exploration half (334 trials) and a locked half (333 trials); the list was time-stamped on 9 December 2026. Looks at answers used the exploration half, with two exceptions named below.

| Observation | Where | What we changed |
|---|---|---|
| The block moved the forecasts (it changed 31% of them by more than 0.5 on the log-odds scale), but the moves carried almost no information about the answers. In the third of the trials that moved most, the block scored lower (difference -0.060, 95% interval -0.122 to +0.018) | All trials; exploration half | A shorter block of strong results only (section 7) |
| The size of the model's move was unrelated to the strength of the results it named. An instruction to move in proportion to strength did not change that | All trials; one exploratory run | The prompt is left as it is; weak results are no longer shown |
| A block cut down to results with a replication probability of 0.8 or more held a tenth of the text and scored like registry text alone (-0.003 against arm R, +0.012 against the full block; single runs, both intervals include zero) | Exploration half, five runs | That rule becomes the rule of the block |
| Scores computed from the cards' results ranked the answers no better than chance. The one kind of paper that leaned the right way was an earlier randomised trial of the trial's own drug with a matching outcome | Exploration half | The selection of papers was revised (section 7) |
| Reviews that repeat one earlier trial's result were named next to that trial, and one drug was confused with another through a shared code name | Reading of 30 trials | Repeats are marked in the block; the selection was corrected |
| Trials whose target had no mouse-model support succeeded less often than GPT-5.1 expected: 56% against 79% of questions positive, where its forecasts were 45% and 53% (189 trials with a known target; one of twelve flags examined). Checked once on the locked half by a rule fixed beforehand, the flag pointed the same way with a similar size and its interval included zero. Not confirmed | Exploration half, then the locked half; later all 189 trials by phase | Two biology cards per trial that state the finding, including "none found" (section 6) |
| A proprietary model cannot be hosted by a user who must keep data, prompts and answers on its own machines | Not from the data | An open-weight model takes the place of the proprietary replication model, and its result counts on its own (sections 3 and 5) |

- **What this means for the status of the second run.** Version 1 says: "Any other run on the test trials after the first result is exploratory" and "A change that was tuned on the answers of the test trials ends their use for a confirmatory test." Both apply. The second run on the trials of the first run (section 3) is therefore pre-specified and frozen, and exploratory. It is reported for all trials and separately for the exploration half and the locked half. For the two biology cards neither half is untouched.
- **No confirmatory test in this version.** A test that cannot be shaped by outcomes needs trials whose answers do not exist yet. It is not part of this experiment; what is learned here can be used in later CT Open rounds.

## 3. Hypotheses

**All contrasts are pre-specified and exploratory** (section 2). They are run on the trials of the first run.

- **A1, main contrast.** Adding the revised evidence block (arm E: the two biology cards and the strong results of the listed papers) to the registry text (arm R) raises the combined ROC AUC. Tested on the forecasts averaged over five runs, first on Gemma 4 31B.
- **Fixed order of the models.** A1 is tested first on Gemma 4 31B at 5%. GPT-5.1 is run, and A1 tested on it at 5%, only if the test on Gemma passes. Otherwise no forecast of the second run is requested from GPT-5.1. Testing in this order keeps the chance of a false gain on either model at 5% with no further adjustment. A gain on Gemma counts whatever GPT-5.1 shows, and is reported with GPT-5.1's estimate and interval where GPT-5.1 was run.
- **One-sided tests.** Every hypothesis of this version states a gain, so every test is one-sided. A drop is reported with its estimate and its 95% interval and is not tested. The two-sided p-value used in version 1 is reported beside the one-sided one.
- **Secondary, on each model that is run,** one-sided, adjusted together by Holm's method within a model. A contrast is called supported only at an adjusted p < 0.05.

| | Contrast | Question | Expectation |
|---|---|---|---|
| A2 | B against R, all trials | Do the two biology cards alone add? | Small: the cards can say something for 39% of the trials |
| A3 | B against R, trials whose cards were assessed | Do the cards add where the target and the disease are known? | Positive |
| A4 | E against B | Do the strong results of papers add on top of the biology cards? | Open; the first run's variant suggests no |


## 4. Sample

- **Trials.** Every question with an official answer in CT Open Winter 2025, Summer 2025 and Summer 2026: 1,805 questions on 669 trials. The list of questions is [`sample_questions.csv`](sample_questions.csv) in this folder, unchanged from version 1; it holds no answers.
- **Clean rule, unchanged.** A trial belongs to a model's sample if its first public result is dated more than one month after the model's stated training cut-off.

| Model | Stated cut-off | Trials | Questions | Superiority, Endpoint, Comparative Effect trials |
|---|---|---:|---:|---|
| GPT-5.1 | 30 Sep 2024 | 667 | 1,802 | 509, 136, 86 |
| Gemma 4 31B | January 2025, stated on the model card; taken as 31 Jan | 654 | 1,778 | 499, 134, 84 |

- **Gemma's sample** is the sample that version 1 computed for 31 January 2025 (the column for Gemini 3.1 Pro in the list of questions).
- **Development set, unchanged.** 40 trials drawn at random (seed 20261201) from the Fall 2026 pool. Every test of the changed code used these trials only.
- **No forecast of the second run is requested for a test trial before the second freeze.** The script enforces this as before. One step reads labelled trials before the freeze: the own-results check of section 7, by a model that is not a forecaster.

## 5. Forecaster

- **How requests are sent.** As in version 1: a script built on [Inspect AI](https://inspect.aisi.org.uk), version 0.3.295; no agent and no tools; one trial per request; through [OpenRouter](https://openrouter.ai) with one provider fixed per model and fallbacks off; reasoning effort `high`; output as JSON by schema; sampling at defaults.
- **Models.**
  - `openai/gpt-5.1`, provider OpenAI, flex tier, as in the first run (snapshot `gpt-5.1-20251113` in every request of the first run).
  - `google/gemma-4-31b-it`: open weights under the Apache 2.0 licence, 31 billion parameters, a context of 256,000 tokens, released on 2 April 2026. Its model card states a cut-off of January 2025 for the training data. For this test it is served by DeepInfra at 8-bit precision (the provider's flex tier). In the test on development trials every request was answered by the snapshot `google/gemma-4-31b-it-20260402`. The snapshot and provider of every scored call are reported.
- **Why an open-weight model.** Users who must keep their data, prompts, answers and computing under their own control cannot send them to a proprietary model. For open weights the release date is also a hard upper bound on what the model can hold, which a closed model cannot offer.
- **Registry input, prompt, output, named evidence, failures, masked identifier probe, no-web-search checks:** as in version 1, section 5, with these differences:
  - The paragraph on how to read the evidence describes the new block (section 7). The forecasting instructions and the rules are unchanged, word for word.
  - In arms B and E the paragraph also says what is known about genetic and mouse-model support of a target and a trial's chance of success, by phase:
    - **Published studies** (Minikel et al. 2024; King et al. 2019; Razuvayevskaya et al. 2024): with human genetic support for the disease, programmes reached approval about 2.6 times as often. The gain lies in phases II and III, and hardly in phase I. Trials stopped for lack of efficacy less often had such support, or a mouse knockout that mimics the disease.
    - **CT Open's training questions:** phase 3 endpoints were met in 66 to 69% of questions with either kind of support, against 56% with neither; phase 2 questions showed no difference.
    - **How to use it:** a finding shifts the odds and is not a verdict; it weighs in phase 3 and little in phase 2; NOT ASSESSED gives no information; the genetics card covers inherited variants only.
    - Arm R's prompt has no such paragraph.
  - A line of a biology card can be named as evidence by its ID (`G1`, `M2`), and a card's finding as a whole as `G` or `M`.
  - The field that says whether an outcome is primary or secondary stays empty in every arm, as it was in the first run. An exploratory rerun of arm R with the field shown found no gain (difference -0.013, p = 0.10, half of the trials).
  - One API key, used for this experiment only.
- **Runs.** Five separate runs for each of the arms R, B and E on a model, in turn: on Gemma 4 31B first, and on GPT-5.1 only if section 3 says so. The five runs are averaged per question on the log-odds scale. Arm R is run again under the second freeze; the forecasts of the first run are not reused.

## 6. The two biology cards

Every trial gets a human genetics card and a mouse model card. Both are written by code, with no model, from public data.

1. **From the trial to a target and a disease.** The trial's experimental drugs are matched to the drug tables of [Open Targets](https://platform.opentargets.org) (release 26.03). A drug counts when a mechanism of action is recorded by which it changes the activity of a human gene product (inhibitor, antagonist, agonist, modulator, degrader and the like). The trial's condition is matched to a disease by exact name or exact synonym; where that finds nothing, by the MeSH code that ClinicalTrials.gov derives for the condition, and then by a name made of the same words. A term with more than 500 subtypes ("neoplasm", "metabolic disease") is a category and is not matched. Where a head-to-head trial lists two drugs as experimental, the drug of the second-named arm of a CT Open question that compares the two is the comparator, and its targets do not enter the cards.
2. **Evidence.** For the target and the disease with its subtypes, the evidence records of the Open Targets Platform (the release is recorded with every record; 26.09 at the time of writing). Genetics card: GWAS credible sets with a locus-to-gene score, gene burden tests, ClinVar, Gene2Phenotype, Orphanet, ClinGen, Genomics England panels and UniProt; germline sources only. Mouse model card: phenotypes of mice with the target gene altered, matched to the features of the disease. This is not a test of the drug in animals. The sources that could carry a trial's own result (known drugs, literature co-mentions) are not read.
3. **Date rule.** A record counts only if it is dated before the trial's information date (section 7, point 3). A record with a year only is dated to the last day of that year. Records dated later are left out and counted on the card. A few records carry no date (about 1.5% of mouse records, under 0.2% of genetic records). A mouse record without a date counts, and the card marks it: it describes mice with the gene altered and cannot report a trial's result. A genetic record without a date does not count, and the card says how many were left out. **Retracted papers:** a record whose cited papers are all retracted does not count, and the card says how many were left out. A paper counts as retracted when PubMed lists it as a Retracted Publication. When the cards were built, none of the 2,840 papers cited by the records was retracted, by PubMed or by OpenAlex.
4. **Three findings, never to be confused.**
   - **FOUND,** with a grade. Genetics: strong = a rare-variant or Mendelian record scored 0.5 or more, or a credible set with a locus-to-gene score of 0.8 or more, or credible sets of two studies at 0.5 or more; moderate = one credible set at 0.5 or more, or a weaker rare-variant record; weak = only credible sets below 0.5. Mouse models: strong = a phenotype match of 0.6 or more, or two models at 0.4 or more; moderate = one model at 0.4 or more; weak = below 0.4. The card lists up to five records, strongest first, and says whether the direction of the genetic effect fits the drug's action where the source gives a direction.
   - **NONE FOUND:** the target and the disease are known, the sources were searched, and they hold nothing dated before the information date.
   - **NOT ASSESSED,** with the reason: no drug; the drug is not in the database; no mechanism recorded; the drug does not change the activity of a human gene product; the condition could not be matched to a specific disease. The card says that this is not an absence of evidence.
5. **A ClinVar record counts** only when it says that a variant causes or changes the risk of the disease. Records on drug response, and benign or uncertain variants, do not count.
6. **The grades were fixed without outcomes.** No answer is read by the card code. The thresholds for the genetics card follow the rule under which the lead of section 2 was found (a credible set at 0.5 or more, or any rare-variant source); the grades among "found" are a description, and the contrast of interest is "none found" against "found".
7. **What the cards hold** (state at the time of writing; fixed by hash at the freeze).

| | Test trials (669) | Development trials (40) |
|---|---:|---:|
| Cards assessed | 264 | 14 |
| Genetics: found / none found | 77 / 187 | 3 / 11 |
| Mouse model: found / none found | 63 / 201 | 4 / 10 |
| Not assessed | 405 | 26 |

   Not assessed, all 709 trials: drug not in the database 186, no mechanism recorded 128, condition not matched to a specific disease 55, drug does not change the activity of a human gene product 50, no drug 12.
8. **Check against the earlier features.** On the 189 trials for which the lead of section 2 was computed, the cards reproduce genetic support for 40 of 42 trials and mouse-model evidence for 29 of 38; they find support for 2 and 13 further trials. The differences come from the newer release, the date rule by day, the ClinVar rule and the comparator rule.

## 7. Paper set and the evidence block

1. **Frozen paper set, revised.** The papers for every trial are selected by code, with one selection method and no model. The rules were revised after the first run, in response to what it showed, and corrected for defects found in it; they are not published. The selection reads the registry protocol, the wording of the questions, the registration date and the date of the first public result, and no answer and no result. The list holds 52,278 papers in 79,544 pairs of trial and paper.
2. **Earlier papers on the trial's own drug** can be part of a trial's set, as before.
3. **Information date, per trial:** the earlier of the round's cut-off and the day before the trial's first public result. Every paper entered PubMed before it. The step that builds a trial's block asserts this again.
4. **No results of the trial itself.** The four layers of version 1 stay: removal by code at selection; removal by code when the block is built; one request per pair to a model that is not a forecaster (GPT-5.4 mini), which reads the registry entry and the paper and never an outcome or a question; and a person's reading of the flagged pairs. A card enters a block only when the model check has judged its pair. For the second run 10,438 pairs of test trials were judged that had no verdict from the first run, because papers deeper in the lists and new cards can now enter a block. 95 pairs whose card was rebuilt from a full text were judged again. 5 were flagged. After reading, 3 were put back, because each is a meta-analysis whose literature search ended before the trial's results existed; 1 stays in by the rule for a paper on another drug; 1 stays removed.
5. **What a paper looks like in the block.** Only papers with a card on a study in people are shown, each as its card cut down to its strong results: the results with a replication probability of 0.8 or more. A result with a lower value, with an upper bound only, or without a value is not shown. A paper without such a result is not shown. Abstracts are not shown. Every shown paper has a header with its year, why it is on the list and its title. Where several shown papers report one earlier trial, by its registry number, the later ones say so in their header, and a review or pooled analysis is marked as one.
6. **Absence is stated.** The first line under the papers says how many listed papers are shown and how many are not: papers whose card has no strong result, and papers without a card on a study in people. Where no listed paper has a strong result, the block says "NONE FOUND".
7. **Order and cap.** After the two biology cards, a trial's papers in the frozen rank order until 350,000 characters. The block ends at the first card that does not fit whole. Against version 1, the strong results are taken from every listed paper with a card, not only from the papers that fitted under the cap of the first run.
8. **Where cards come from.** As in version 1: the record of each paper comes from the extraction pipeline that won the Claims competition round of 25 November 2026; the procedure that turns a record into a card is fixed and not published. Only cards built by the second freeze enter: 42,815 at the time of writing, 13,925 of them from the first run and 28,890 built for this run from extraction records that had no card. Papers that had no extraction record at the first run were processed by the pipeline before the freeze: 16,719 of 16,724 now have a record, 4,803 of them from the full text. A card made from a title and abstract, because no full text could be had, is marked so in the block (14,242 cards). Where a full text was obtained after such a card was made, the card was made again from the full text (725 cards).
9. **What the blocks hold** (state at the time of writing; fixed by hash at the freeze). 601 of the 669 trials have at least one strong result. The median trial shows 22 papers with 110 strong results; the median block has about 90,000 characters and the largest about 345,000. The cap cuts the lists of 8 trials. 484 shown papers are marked as a repeat of an earlier trial.
10. **Strength columns** are computed by code as in version 1, section 7, point 12, and are shown with every result.

## 8. Arms

| Arm | Evidence block | Models | Runs |
|---|---|---|---|
| R | None | Gemma 4 31B; GPT-5.1 if the test on Gemma passes | Five |
| B | The two biology cards | Gemma 4 31B; GPT-5.1 if the test on Gemma passes | Five |
| **E** | The two biology cards and the strong results of the listed papers | Gemma 4 31B; GPT-5.1 if the test on Gemma passes | Five |

- Arms B and E name the results they rely on, as the evidence arms of version 1 did; arm R keeps the plain output. The first run's control for that output form found +0.0065 (95% interval -0.009 to +0.022), and it is not repeated.
- Arms B and E carry the paragraph of section 5 on what genetic and mouse-model support mean for a trial's chance of success. A contrast with arm R therefore tests the cards together with that guidance.
- The second-pass arms of version 1 (RM, P, PD, G, T, DT) are not part of this version. Arm G's question, database evidence on the target, is taken up by the biology cards.

## 9. Measures and analysis

- **Primary measure, test and intervals:** as in version 1, section 8, except that the test is one-sided. Combined ROC AUC; paired permutation by trial, 10,000 permutations, one-sided for a gain, seed 20261207; bootstrap over trials within rounds, 2,000 samples, which gives the one-sided 95% lower bound and the 95% interval. The two-sided p-value comes from the same permutations.
- **One test per contrast and model,** when all runs of the model's three arms are complete. Gemma 4 31B is run and analysed first; its test of A1 decides whether GPT-5.1 runs (section 3).
- **A3** uses the same test on the trials whose biology cards were assessed. Which trials these are is fixed in the frozen block files.
- **Reported for every contrast:** the measures and splits of version 1 (question type, round, phase, recall answer, probe), and in addition: the exploration half and the locked half of section 2; trials with and without a strong result of a paper; trials with and without a shown earlier randomised trial of the own drug with a matching outcome; and the finding of each biology card (found, none found, not assessed).
- **Named evidence, reported:** as in version 1, and how many named entries are lines or findings of a biology card.
- **Combined forecast with the registry model, contamination analyses:** as in version 1.

## 10. Power

- **The sample** is that of the first run, whose interval for D against R had a half-width of 0.022. A1 can show a gain of about 0.03 or more on a model. Under the fixed order each model is tested at the full 5%, one-sided, which for a gain is a lower bar than the two-sided 5% test of version 1.
- **The biology cards can change the forecast of at most 264 of the 669 trials,** and evidence was found for 77 (genetics) and 63 (mouse models). A gain on the combined measure over all trials (A1, A2) is therefore expected to be small. A3 is the contrast where the cards can show; with about 264 trials its interval is roughly 1.6 times as wide as that of A1.
- No contrast of this version has been simulated anew. The figures above are arithmetic from the first run.

## 11. Blinding, stopping, deviations

- Forecast files hold no answers. The analysis script is the only code that reads answers. It is run once per model and contrast when the runs are complete. No interim looks. The analysis of Gemma 4 31B comes before any forecast of GPT-5.1 and decides only whether GPT-5.1 runs; no frozen file changes after it.
- The rules of version 1, section 10, stay: one change is allowed after a freeze, removing a paper that leaks a trial's own results; any further run on the trials of part A is exploratory and needs a manifest of its own; every deviation is listed with date and reason.
- GPT-5.1 shuts down on 1 April 2027. Gemma 4 31B has open weights and cannot be withdrawn.

## 12. Freeze and how it can be verified

As in version 1, section 11, with a manifest and an OpenTimestamps proof of their own, made before the first scored request of the second run. The manifest lists the SHA-256 hash of this plan, the list of questions, the trial text without answers, the paper list with its ranks, the biology cards with the database records they were built from, the evidence block of every trial in both renderings, the verdicts of the own-results check, the prompts, the scripts, the settings and the package versions. When a model's runs are complete, the hash of its forecast files is time-stamped before the analysis script runs on them.

## 13. What was run before the second freeze

- **On the 40 development trials:** the changed code and its tests; arms R, B and E once and the probe on ten trials with Gemma 4 31B (40 requests, all answered by the fixed provider, every reply valid, no tools); a dry run of the analysis script with made-up labels. After the reading guide of section 5 was added, arms B and E once more on the same ten trials: 20 requests, 27 of 27 answers valid in each arm, and the paragraph is in every request. Its effect cannot be judged on ten trials; between two earlier runs with an unchanged prompt a question's forecast moved by 0.34 on the log-odds scale on average.
- **On the test trials, without outcomes, questions or answers:** the revised selection; the biology cards; cards for listed papers with an extraction record and no card, and cards made again from a full text obtained later; the blocks; the own-results check for the pairs without a verdict.
- **On the test trials, with answers,** before this version was written: the first run and the exploratory analyses and runs of section 2. They are the reason for the status of part A.
- **Not run:** any forecast of arms B or E for a test trial.

## 14. Interpretation

| Result | Statement |
|---|---|
| A1 positive on both models | The revised evidence improves the forecasts of a frontier model and of an open-weight model, with the size and the interval for each. Exploratory: the trials' answers shaped the design |
| A1 positive on Gemma, not on GPT-5.1 | A gain on the open-weight model, a valid result for it; GPT-5.1's estimate and interval are reported beside it. Exploratory |
| A3 positive, A1 not | The biology cards help where the target and the disease are known, and the whole block does not; a lead for a test on trials whose answers do not exist yet |
| A1 does not pass on Gemma 4 31B | GPT-5.1 is not run; Gemma's estimate and interval are reported. The revised block does not improve forecasts of registered trials either. Together with the first run this argues that, for a trial that is already registered, the published evidence is largely reflected in the registry record and the model's own knowledge |
| E or B is worse | Reported with its estimate and interval; the tests are one-sided, so a drop is not tested |

## Limits

- **The design of this version was shaped by the answers of the trials it is run on.** Every contrast of this version is exploratory; none can confirm a gain.
- The lead behind the biology cards is one of twelve flags examined, was not confirmed on the locked half, and comes from trials with a known target, 28% of the sample at the time.
- The biology cards cover 264 of the 669 test trials (39%). For 295 test trials the drug's target is not known to the card code (the drug is not in the database, or no mechanism is recorded); new and code-named drugs are the largest group.
- Germline sources only: for most cancer trials the genetics card reads "none found", which says little about a target whose evidence is somatic.
- The database records come from a release later than the information dates. Almost every record is dated, but how targets and loci are curated can reflect later knowledge.
- How each registry condition was matched to a disease has not yet been read by a person in full.
- Gemma 4 31B is served at 8-bit precision by one provider. Its cut-off is the maker's statement.
- The limits of version 1 on the registry text, the card procedure, the probe and the no-search checks stay.
- Of the 41,091 papers listed for the test and development trials that are not pre-clinical studies, 167 have no card: 156 whose record gave no usable card, 6 with a record of the abstract only, and 5 without a record. Only cards built by the freeze enter.
- A third of the cards (14,242 of 42,815) were made from a title and abstract, because no full text could be had; most of these papers have no open copy. Such a card shows a strong result less often: 11% of them against 32% of cards made from a full text. Whether a card made from an abstract informs the forecaster better than the abstract itself was not tested, and other ways to use papers that are not openly available were not explored.

## Code and logs

At the second freeze this folder holds this plan, the freeze manifest of the second run and its timestamp proof, next to the files of version 1. The prompts, the scripts for the biology cards, forecasting, checking and analysis are fixed by hash in the manifest and are added with the results, together with the logs and the forecast files. The selection rules and the card procedure for papers stay unpublished; their outputs are fixed by hash.

## Changes since version 1 (8 December 2026)

| Version 1 | This version | Learned from the first run |
|---|---|---|
| H1 on GPT-5.1, then on GPT-5.4 only if GPT-5.1 passes; replication on Gemini 3.1 Pro preview | The main contrast on Gemma 4 31B (open weights) first, and on GPT-5.1 only if the test on Gemma passes (fixed order, each at 5%); GPT-5.4 and Gemini dropped | A user must be able to host the model; GPT-5.1 showed no gain in the first run |
| Two-sided tests | One-sided tests for a gain; the two-sided p-value is reported beside | Not from the first run's answers: every hypothesis states a gain. The first run's difference was below zero, so a one-sided test would not have changed its result |
| No evidence on the target in the first pass | A human genetics card and a mouse model card for every trial, with "none found" and "not assessed" stated | Missing support for the target went with fewer successes than the model expected (a lead, not confirmed) |
| Cards in full and abstracts, until 350,000 characters | Only results with a replication probability of 0.8 or more; no abstracts; from every listed paper with a card | The model moved as far on weak results as on strong ones; the short block scored like registry text with a tenth of the text |
| The block gives papers and nothing on what is missing | The block says how many papers are not shown and why, and "NONE FOUND" where nothing strong exists | A model cannot tell a searched gap from an unsearched one |
| One trial reported in several papers appears several times | Repeats and reviews are marked in the header | Reviews were named next to the trial they repeat |
| Selection rules version 3 | Version 4, not published; outputs fixed by hash | Which kinds of paper leaned the right way, and defects found in the first run |
| Arms R, D, S, RN in a first freeze; six arms in a second | Arms R, B, E | Arm B isolates the two cards; the strength columns and the output form were examined in the first run |
| H1 confirmatory on the labelled trials | The second run on the labelled trials is pre-specified and exploratory; this version has no confirmatory test | The rule of version 1 for changes made after the first result |
| Two API keys | One key, used for this experiment only | As it was done in the first run |
| Prompt of version 1 | Unchanged, apart from the description of the new block, how a biology card is named as evidence, and, in arms B and E, what published studies and CT Open's training questions show about genetic and mouse-model support and a trial's chance of success, by phase | An instruction to weigh by strength did not change the model's behaviour. The model's forecasts reflected only part of the gap between trials with and without support for the target (a lead, not confirmed) |

## Status

**Plan for the second freeze. No forecast of the second run has been requested for a trial of the test set.** The first run, its result and the exploratory work that followed are described in section 2.

## References

- Fezzi C. (2026). Leakage, recall and the limits of temporal holdouts: auditing LLM forecasts of Phase 3 cancer trial completion. [arXiv:2611.37981](https://arxiv.org/abs/2611.37981).
- King E. A., Davis J. W., Degner J. F. (2019). Are drug targets with genetic support twice as likely to be approved? Revised estimates of the impact of genetic support for drug mechanisms on the probability of drug approval. PLoS Genetics 15(12), e1008489. [doi:10.1371/journal.pgen.1008489](https://doi.org/10.1371/journal.pgen.1008489).
- Minikel E. V. et al. (2024). Refining the impact of genetic evidence on clinical success. Nature 629, 624-629. [doi:10.1038/s41586-024-07316-0](https://doi.org/10.1038/s41586-024-07316-0).
- Razuvayevskaya O. et al. (2024). Genetic factors associated with reasons for clinical trial stoppage. Nature Genetics 56, 1862-1867. [doi:10.1038/s41588-024-01854-z](https://doi.org/10.1038/s41588-024-01854-z).
- van Zwet E. W., Goodman S. N. (2022). How large should the next study be? Predictive power and sample size requirements for replication studies. Statistics in Medicine 41(16), 3090-3101. [doi:10.1002/sim.9406](https://doi.org/10.1002/sim.9406).
- Wang J. et al. (2026). CT Open: an open-access, uncontaminated, live platform for the open challenge of clinical trial outcome prediction. [arXiv:2604.16742](https://arxiv.org/abs/2604.16742).
- Gemma 4 31B model card: https://huggingface.co/google/gemma-4-31B-it
- Open Targets Platform: https://platform.opentargets.org
