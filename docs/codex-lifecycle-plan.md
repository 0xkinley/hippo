# EvoLab: from question to paper. Build plan for Codex

Paste this whole file into Codex (or tell Codex: "Read docs/codex-lifecycle-plan.md and do Milestone N").
Order: 1 → 2 → **2.5 (catch-up)** → 3 → 4 → 5 (clinical track) → 6 (data protection). Do ONE milestone per session. Stop at the end of each milestone, show the live run, and wait for approval.

---

## 0. Read this first (applies to every milestone)

### What EvoLab is
EvoLab (`/Users/aliceho/Desktop/YTD`) is a local "self-evolving AI scientist": Python 3.13 + NumPy backend
(`evolab/`), plain HTML/CSS/JS dashboard (`evolab/ui/`), local AI through Ollama (`qwen3:4b`, see
`evolab/ai_planner.py`). Studies live in `.evolab/projects/<id>/`. Read `README.md` fully before starting.

Existing pieces you must reuse, not rebuild:
- `tabular.py` (plan → agent → sealed final exam → replay), `agent.py`, `feature_sandbox.py`
- `reviewer.py` (Reviewer 2), `memory.py`, `publish.py` (paper.md, CITATION.cff, Zenodo draft)
- `review_plan.py`, `pubmed_review.py`, `screening.py` (PubMed search + local-AI screening + cited summary),
  `trial_results.py` (ClinicalTrials.gov, any NCT ID)
- `datasources.py` (OpenML catalog + fetch), `harmonize.py`, `multisite.py`, `delong.py`
- UI: `app.js` (home "folder shelf", study pages, guide, notebook), `review.js`, `multisite.js`, `methods.js`

### The product goal
A researcher (first user: a cardio-oncology PhD researcher who treats mice with chemotherapy, adds stress or
hypertension, measures heart function by echocardiography and gene/protein expression, and wants to compare
mouse findings with human data) should be able to go through ONE project:

**Ask → Know → Design → Simulate → Run & analyse → Write**

Each folder on the home shelf becomes a *research project* that moves through these six stages. Existing
studies (prediction studies, reviews, multi-site studies) become *pieces inside* a project.

### Non-negotiable integrity rules (EvoLab's whole promise)
1. **Never hand-write results, screening decisions, summaries, predictions or paper text into data files or
   code.** Everything the user sees as a result must be produced by EvoLab's code from real inputs. Test
   fixtures are fine inside `tests/` only.
2. **Never hard-code anything specific to one question, drug, trial, disease or dataset** in product code
   (an earlier version hard-coded a vitamin B12 trial; that must never happen again).
3. **Every AI-generated item records who made it** (`"by": "<model> (local AI, check before relying)"`) and
   the UI shows that label. Anything not produced by EvoLab is shown as "unverified".
4. **Every AI call uses a JSON schema** (Ollama `format`), is validated after parsing (enums, IDs that must
   exist, numbers in range), and has a fallback when the model is down or answers badly. Pattern:
   `ai_planner.py`, `screening.py`.
5. **Simulated data is never mixed with real data.** It is stored separately, every table/figure built from it
   is stamped "SIMULATED – virtual mouse", and Reviewer 2 rejects any conclusion that rests on simulation alone.
6. **Numbers in written text must come from the analysis output.** A checker verifies that every number in a
   drafted paragraph appears in the stored statistics JSON; otherwise the paragraph is rejected and redrafted.
7. **Plain language first, details on demand.** Every screen says what is happening and why (see the existing
   `studyGuide()`), jargon gets the existing `tip()` hover explanation.
8. **External network calls only on a user click** and only to allow-listed hosts (PubMed/NCBI, OpenML,
   ClinicalTrials.gov, and any host you add in this plan). Uploaded lab data never leaves the machine except to
   the local model.

### Engineering rules
- **Version control first:** this folder is NOT a git repo. Before Milestone 1, run `git init`, add a
  `.gitignore` (`.venv/`, `.evolab/`, `__pycache__/`, `design/backup*`), and commit the current state. Commit
  at the end of every milestone with a clear message. Do not use `design/backup-*` folders for backups anymore.
- Dependencies: you may add `scipy` and `statsmodels` (pin versions in `requirements.txt`) for statistics, and
  `python-docx` for Word export. Nothing heavier without asking.
- Keep the visual style (thick black borders, flat colours, `.panel/.badge/.metric/.btn` classes, hard shadows,
  folder shelf). Everything must work at phone width (375 px, no horizontal scroll) and in dark mode.
- Tests: `source .venv/bin/activate && python -m unittest discover -s tests` must pass, plus
  `node --check` on every JS file you touch. Use injectable fakes for the AI and network (see `AI_SEND`,
  `AGENT_SEND`, `CODE_SEND`, `REVIEW_SEND` in `tabular.py`). Tests never call real Ollama or the internet.
- **Live verification on a COPY of the workspace, never the real `.evolab/`:** copy `.evolab` into a temp
  folder and run `python -m evolab --root <copy> serve --port 8798`, then use the browser.
- Long AI work (screening 100 papers, extracting effects) must run as a **background job with progress**
  (store progress in the project folder, poll it from the UI), not one long HTTP request.

### Sub-agent review (do this at the end of every milestone)
If your environment supports sub-agents, start these four in parallel with the milestone's diff and the
checklist below; otherwise do four separate, sequential review passes yourself. Fix everything they find,
then re-run tests and the live check.
1. **Integrity reviewer:** searches the diff for hand-written results, question-specific hard-coding, AI output
   without a "by" label, simulated data reachable from real-data views, numbers in text not traceable to stats.
2. **Statistics reviewer:** checks every statistical method against its assumptions, small-sample behaviour
   (n = 3–12 per group), multiple-comparison handling, effect sizes and intervals, and that tests are chosen
   from the design, not after seeing results.
3. **Researcher-UX reviewer:** walks the flow as a biology PhD student who is not a programmer or
   statistician: is every step understandable, is the next action obvious, does it save time compared with
   Excel + GraphPad + Word? Checks phone width and dark mode.
4. **Test reviewer:** checks that new behaviour has tests, including failure paths (model down, bad AI answer,
   bad upload, network error), and that no test touches the network.

Write the four review reports to `docs/reviews/milestone-N.md` with what was found and how it was fixed.

---

## Milestone 1 (≈25%): Research projects + Ask + Know (evidence and gap map)

### 1A. The research project shell
- New module `evolab/projects_lifecycle.py` (or `lifecycle.py`): a *research project* stored at
  `.evolab/research/<id>/project.json` with: `question`, `created`, `stages` (ask, know, design, simulate,
  analyse, write) each with `status` (not started / in progress / done / needs attention) and `summary`,
  and `pieces` (links to existing review plans, studies, datasets).
- API: `POST /api/research-projects` (create from a question), `GET /api/research-projects`,
  `GET /api/research-projects/<id>`, `POST .../<id>/stage/<stage>` (updates).
- Home shelf: each research project is a folder. The folder label shows the question and a **6-step progress
  strip** (Ask • Know • Design • Simulate • Analyse • Write) with the current stage highlighted. Existing older
  studies still appear as folders (keep them working).
- Opening a project shows a **project page** with the six stages as a vertical journey. Each stage card: what it
  does in one sentence, its status, its key output, and one primary button ("Start", "Continue", "Review").
  Reuse `studyGuide()` style for "what's happening and why".
- "New research" now starts by creating a project from the question (keep the old dataset flow reachable as
  "Analyse a dataset" inside the project, and from "or try an example").

### 1B. Ask
- The question box helps the researcher sharpen the question: the local AI proposes a structured version
  (population/model, exposure or intervention, comparison, outcomes, time frame; for animal work also species,
  strain, sex) as editable fields. The researcher confirms. Stored in `project.json` as `question_structured`.
- Search terms are built from the structured fields (fix the current problem where filler words like
  "Does … protect against" end up in the PubMed query). Show the exact query and let them edit it.

### 1C. Know: evidence and data map
- Run, as one background job with a progress bar:
  1. PubMed search (reuse `pubmed_review.run`) + local-AI screening (reuse `screening.run`, keep the strict
     prompt). Raise the screening speed issue: show "about N minutes", allow stopping and resuming.
  2. ClinicalTrials.gov search for trials with posted results (reuse `trial_results.find_trials`).
  3. Open datasets: OpenML catalog matches (reuse `datasources.suggest`) **and a new GEO search**
     (NCBI E-utilities `db=gds`, allow-list `eutils.ncbi.nlm.nih.gov`) returning dataset ID, title, organism,
     sample count, platform, link. Do not download GEO data in this milestone; just list it with organism
     clearly shown (mouse vs human).
- **Evidence extraction:** for every included paper, the local AI extracts (schema-validated, from title +
  abstract only, with a confidence field): species/strain/sex/age, model (e.g. doxorubicin cumulative dose
  mg/kg and schedule, angiotensin II, restraint stress), endpoints measured (EF, FS, LVIDd, heart weight,
  troponin, genes/proteins named), time points, direction of effect, n if stated, key numbers if stated.
  Store as `evidence.json` with PMID and `by` label. The researcher can correct any row (edited rows are
  marked "checked by researcher").
- **Gap map page** (the main output of Know). Plain-language sections:
  - *What is established*: findings supported by ≥2 included studies, grouped by endpoint, with species tags
    (mouse / rat / human / cells) and citation chips.
  - *Where studies disagree*: same endpoint, opposite directions, with the studies on each side.
  - *What nobody has tested*: combinations missing from the evidence matrix (e.g. drug × stressor × endpoint
    × time point), computed by code from `evidence.json`, not invented by the AI; the AI only words them.
  - *Human evidence*: trials and human studies, plus GEO human datasets; with "matches the mouse finding /
    contradicts / no human data".
  - An **evidence matrix** visual: rows = interventions/combinations, columns = endpoints, cells coloured by
    number of studies and direction; empty cells = gaps. Clicking a cell lists the papers.
- Reviewer 2 (new rule set for Know): flags if fewer than 5 included papers, if all evidence is from one lab or
  one species, if most extractions have low confidence.

### 1D. Done when
- Live run on a workspace copy with the question "Does chronic stress worsen doxorubicin-induced
  cardiotoxicity in mice?": project created, structured question confirmed, search + screening + extraction
  complete with progress shown, gap map shows established / disagree / untested / human sections with real
  citations, matrix works, every AI item is labelled, phone + dark mode OK.
- Tests for: project lifecycle API, structured question validation, GEO search parsing (mocked), extraction
  validation and correction, gap computation from a fixture evidence set (deterministic), Reviewer rules.
- Sub-agent reviews written to `docs/reviews/milestone-1.md`. Commit.

---

## Milestone 2 (≈25%): Design + the virtual mouse

### 2A. Design: the agent proposes experiments
- From the gap map, the agent proposes **2–3 candidate experiments** that would fill a specific gap. Each
  proposal is a structured, editable design (schema-validated):
  - question it answers and which gap (link to the matrix cell)
  - animals: species, strain, sex, age; **groups** (e.g. vehicle; doxorubicin; stress; doxorubicin + stress, a
    2×2 factorial), intervention details (drug, dose, route, schedule, cumulative dose), stressor protocol
  - endpoints and time points (echo EF/FS/LV dimensions at baseline, week 2, week 4; heart weight/tibia length;
    qPCR genes with a reference gene; western blot proteins with a loading control)
  - **primary outcome** (one) and secondary outcomes, decided now
  - **sample size per group** from a power calculation (2D) with the effect size source shown
  - randomisation and blinding plan, exclusion criteria, humane end points
  - the papers that justify each choice (citation chips from Know)
- The researcher edits freely, then **locks the design** (fingerprint, like the existing plan lock). Changes
  after locking create a new version with a reason ("protocol deviation"), all versions kept.
- **Pre-registered analysis plan** is generated from the locked design: for each outcome, which comparison and
  which test (rules in Milestone 3), alpha, multiple-comparison method. Stored with the design.
- **ARRIVE 2.0 "Essential 10" checklist** auto-filled from the design, with missing items flagged.

### 2B. The virtual mouse (evidence-based, honest)
This is NOT a biophysical whole-mouse simulator. It is a **statistical virtual mouse** built from published
mouse results, that says how a mouse *might* respond, with uncertainty. Build it in `evolab/virtual_mouse.py`.

1. **Effect records.** From `evidence.json` (Milestone 1), keep rows that have usable numbers for an endpoint:
   control and treated mean/SD/n, or a % change with n, or a reported fold change. Convert to a common effect
   scale per endpoint: absolute change in EF/FS percentage points, % change for others, log2 fold change for
   gene/protein expression. Keep dose (mg/kg cumulative), time point, strain, sex, co-exposure (stressor,
   hypertension model). Records without usable numbers stay as "direction only" and are shown, not used.
2. **Matching.** For a design arm (e.g. doxorubicin 15 mg/kg cumulative, week 4, C57BL/6 male, EF), find
   comparable records: same drug and endpoint required; dose and time within a window (state the windows);
   strain/sex as soft matches (weighted).
3. **Prediction.** Random-effects meta-analysis (DerSimonian–Laird or REML) of matched records → pooled effect,
   **95% prediction interval** (not just the confidence interval), number of studies, heterogeneity (τ², I²).
   Optional simple meta-regression on dose if ≥5 records.
4. **Combinations (e.g. doxorubicin + stress).** If records with that exact combination exist, use them. If
   not, show the additive estimate (doxorubicin effect + stress effect) **explicitly labelled "assumption: no
   interaction, no published data for this combination"** and widen the interval. Never present a combination
   prediction without saying which case it is.
5. **Extrapolation guards.** Outside the dose/time range of the evidence → "outside the evidence, no
   prediction". Fewer than 2 records → "too little evidence". Strain/sex mismatch → warning.
6. **Virtual cohort.** Draw n virtual mice per group from the predictive distribution (seeded, reproducible)
   to produce a **SIMULATED dataset** with the exact same columns the real lab data will have. Uses:
   (a) power/sample size check, (b) dry-run of the Milestone 3 analysis so figures and tests are ready before
   the experiment, (c) "what if" sliders: dose, time point, stress on/off, n per group, with the predicted
   EF curve over time and the chance of detecting the effect.
7. **Self-calibration loop (the "self-evolving" part).** When real data arrive (Milestone 3), compare observed
   effects with the prediction intervals and store calibration records in `.evolab/virtual-mouse/calibration.json`.
   Show coverage ("the virtual mouse's 95% ranges contained the real result in 7 of 9 checks"). If coverage is
   poor, widen future intervals (variance inflation factor estimated from calibration). Feed confirmed real
   results back as new effect records (marked "your lab", weighted like a study).
8. **UI: "Simulate" stage page.** Choose a design arm → see predicted effect per endpoint as a range bar with
   the studies behind it, the assumptions, the confidence level; a time-course chart for echo endpoints; the
   what-if panel; "download simulated dataset" (filename includes SIMULATED). Language: always "might",
   "likely range", never "will".

### 2C. Power and sample size
- `evolab/power.py`: power for two-group comparison (Welch t), one-way and 2×2 factorial ANOVA (main effects
  and interaction), repeated measures via simulation using the virtual cohort. Inputs: effect size from the
  virtual mouse (with a conservative option using the lower end of the interval), SD, alpha, desired power,
  expected attrition. Output: n per group and a plain sentence ("with 8 mice per group you have about an 80%
  chance of detecting a 10-point EF drop if it exists").
- Show the **3Rs message**: how many animals the design uses and how that compares with an unpowered choice.

### 2D. Done when
- Live run: from the Milestone 1 project, the agent proposes experiments filling a gap, the researcher edits
  and locks a 2×2 design, the virtual mouse predicts EF at week 4 for each arm with intervals and stated
  assumptions, power analysis gives n per group, a simulated dataset downloads, ARRIVE checklist shows.
- Tests: design schema + locking + versioning; effect conversion; meta-analysis against known textbook values;
  prediction interval; combination/assumption labelling; extrapolation refusal; reproducible virtual cohort;
  power numbers against known references (e.g. G*Power examples); calibration update math.
- Sub-agent reviews (statistics reviewer is critical here). Commit.

---

## Milestone 3 (≈25%): Run & analyse lab data (the experimental heart of the product)

### 3A. Data in
- Downloadable **templates** generated from the locked design (one row per animal per time point: animal_id,
  group, sex, cage, time point, each endpoint column; separate templates for qPCR raw Ct values and western blot
  densitometry). Also accept the researcher's own Excel/CSV and map columns to the design (reuse the confirmed
  mapping UI pattern from `harmonize.py`).
- Validation on upload, in plain words: animals missing, duplicate IDs, impossible values (EF outside 0–100),
  units, unbalanced groups, time points missing. Nothing is silently fixed; each issue has a fix-or-confirm.
- Real data stored separately from simulated data; every analysis says which it used.

### 3B. Analyses (chosen from the locked analysis plan, not after looking at the data)
Implement in `evolab/lab_analysis.py` (scipy/statsmodels allowed). For each outcome:
- **Two groups:** Welch's t-test (default), Mann–Whitney as sensitivity analysis; mean difference with 95% CI;
  Hedges' g with CI.
- **Three or more groups, one factor:** Welch ANOVA + Games–Howell post-hoc (default), or ordinary ANOVA +
  Tukey if the plan says so; planned contrasts vs control with Holm correction.
- **2×2 factorial (drug × stress):** two-way ANOVA with interaction term; report the interaction first in plain
  words ("stress made the doxorubicin effect larger / didn't change it"); simple effects when the interaction
  is present; partial η² with CI.
- **Repeated echo over time:** linear mixed model (animal as random intercept; group, time, group×time fixed),
  plus per-time-point comparisons with correction as secondary.
- **qPCR:** ΔCt (target − reference), ΔΔCt vs control group mean, fold change 2^−ΔΔCt; statistics on ΔCt (not
  on fold change); check reference gene stability across groups and warn if it differs.
- **Western blot:** target / loading control, normalised to control mean; statistics on log ratios.
- **Assumption checks** shown, not hidden: normality of residuals (with the caveat that tests are weak at small
  n), variance ratios, influential points. **Outliers are flagged, never removed automatically**; exclusions
  need a written reason and are listed in the methods.
- Always report: n per group actually analysed (and who was excluded and why), means/SDs, effect sizes with
  CIs, exact p-values, the test used and why. Plain-language sentence for each result, written by template
  from the numbers (not by the AI).
- **Reviewer 2 lab rules:** primary outcome changed after locking; n below planned; pseudo-replication
  (multiple measurements per animal treated as independent, cells or technical replicates as n); many
  outcomes without correction; claims of "no effect" from underpowered tests; significant result with tiny
  effect; mismatch between test and data shape; ARRIVE items missing.

### 3C. Figures (publication-ready, the researcher starts writing from these)
- `evolab/figures.py`: matplotlib allowed (add pinned). For each outcome: **dot plot with every animal shown**,
  mean ± SD (or median/IQR when the plan says so), consistent colourblind-safe palette per group across all
  figures, optional significance annotations from the analysis output, time-course plots for echo, bar+dots for
  qPCR fold change with individual animals.
- Multi-panel figure builder: pick outcomes → Figure 1 A–D with consistent sizing, panel letters, fonts.
- Export **SVG (editable) and PNG 300 dpi and PDF**, plus an auto-drafted figure legend (n per group, what
  error bars mean, test used, exact p-values) generated from the analysis JSON.
- Same figures can be generated from the SIMULATED dataset before the experiment (stamped SIMULATED), so the
  researcher sees the figure layout in advance.

### 3D. Compare with the virtual mouse and with humans
- Each outcome shows: **observed effect vs virtual-mouse predicted range** ("inside the expected range" /
  "stronger than expected" / "weaker than expected", with what that might mean), and records calibration
  (Milestone 2B.7).
- **Mouse → human translation panel:** map genes/proteins to human orthologs (bundle the MGI/HGNC ortholog
  table as a local file with its source and date, allow refresh on click); show human evidence from the Know
  stage for the same genes/endpoints (trials, human studies, GEO human datasets) and whether the direction
  matches. Clearly labelled "consistency check, not proof".

### 3E. Done when
- Live run: upload a realistic synthetic 2×2 mouse dataset (generate it in a test helper; label it synthetic)
  with echo at 3 time points, qPCR Ct values and western blot ratios; validation catches planted problems;
  analyses follow the locked plan; mixed model and two-way ANOVA results shown in plain words; figures export
  as SVG/PNG/PDF with legends; observed vs predicted comparison updates calibration; translation panel shows
  ortholog mapping.
- Tests: each statistical method against known reference results (textbook/R outputs stored as fixtures);
  qPCR ΔΔCt math; pseudo-replication detection; outlier flagging; figure files created with correct panels;
  number-traceability of plain-language sentences.
- Sub-agent reviews (statistics + researcher-UX are critical). Commit.

---

## Milestone 4 (≈25%): Write the paper + ready for hosting on Cloudflare

### 4A. Writing that matches how researchers write (results first)
- **Write stage page** with the paper as sections in the researcher's order: Figures → Results → Methods →
  Introduction → Discussion → Abstract → References. Each section shows a draft, the sources it used, and an
  edit box. Nothing is final until the researcher accepts it.
- **Results:** generated from the analysis JSON and figures. Sentences are first built by templates with the
  exact numbers ("EF fell from 62.1 ± 3.4% to 48.3 ± 5.1% with doxorubicin (mean difference −13.8 points, 95%
  CI −18.2 to −9.4; n = 8 per group)"), then the local AI may improve flow only. **Number checker:** every
  number in the final paragraph must exist in the analysis JSON, otherwise reject and fall back to the template.
- **Methods:** generated from the locked design + analysis plan + deviations + software versions: animals,
  housing (fields the researcher fills once and reuses), randomisation, blinding, interventions, echo protocol,
  qPCR/western methods, statistics paragraph naming each test and why. ARRIVE checklist attached.
- **Introduction and Discussion:** scaffolds built from the Know stage: what is known (with citations to
  included papers only), the gap, how this study fills it; discussion compares each main result with the
  evidence ("consistent with Smith 2021 and Lee 2023; contrasts with …"), the virtual-mouse comparison, the
  human translation panel, and limitations taken from Reviewer 2 findings. **Citations only from PMIDs in the
  project**; a citation checker rejects anything else.
- **References** formatted from PubMed metadata (Vancouver default, APA option), numbered in order of use.
- **Exports:** Word (.docx with figures embedded and legends), Markdown, and the existing publication package
  (`publish.py`: CITATION.cff, Zenodo draft). Simulated results can never appear in Results; if mentioned, only
  in Methods/Discussion as "pre-experiment simulation" with the label.
- **AI disclosure paragraph** auto-added (what EvoLab did, which model, that the authors checked everything).

### 4B. Polish the whole journey
- Project page shows a single "what should I do next" call to action at all times.
- Onboarding: a 60-second guided tour for first-time users on a demo project (generated with clearly synthetic
  data, labelled as such).
- Performance: background jobs with progress everywhere AI runs; no request longer than a few seconds.
- Accessibility: keyboard navigation, labels, contrast in both themes.

### 4C. Ready for hosting on a Cloudflare subdomain (pilot with real users)
EvoLab currently assumes one local user. Make it safe to run on a server behind Cloudflare:
- **Configuration by environment variables:** `EVOLAB_ALLOWED_HOSTS` (the server currently rejects any Host
  header that isn't localhost; make this configurable), `EVOLAB_ROOT`, `EVOLAB_PLANNER_MODEL`,
  `EVOLAB_OLLAMA_URL`, `EVOLAB_TRUST_CF_ACCESS`.
- **Users and separation:** run behind **Cloudflare Tunnel** (no open ports) with **Cloudflare Access** (email
  one-time-code login). When `EVOLAB_TRUST_CF_ACCESS=1`, read the verified user email from the
  `Cf-Access-Jwt-Assertion` header (validate the JWT against the team's public keys; do not trust a plain
  email header) and give each user their own workspace folder. No user can see another's projects.
- **Data controls:** per-user upload size and storage quotas, "delete my project" and "delete all my data",
  a privacy page stating what is stored, where, and that uploaded data is not used to train models.
- **Disclaimer** on every page footer: research use only, not for clinical decisions; AI output must be checked.
- **Security pass:** CSRF/origin checks still enforced behind the proxy; no secrets in the repo; rate-limit AI
  and external-search endpoints per user; dependency versions pinned.
- **Deployment guide `docs/deploy-cloudflare.md`**, step by step for a non-expert: machine requirements (Ollama
  needs a Mac with Apple Silicon/16 GB+ or a Linux server with a GPU; `qwen3:4b` minimum, larger recommended),
  install, `systemd`/`launchd` service so it restarts, `cloudflared tunnel create`, DNS route for the subdomain,
  Access application + policy (allowed emails), how to add a tester, backups of the data folder, how to update.
- **Feedback button** on every page: saves the tester's comment with the page and stage to a local file the
  owner can export (no third-party service).

### 4D. Done when
- Live run: from the Milestone 3 project, produce a full paper draft in the researcher's order with figures,
  legends, results numbers that pass the checker, methods with ARRIVE, intro/discussion with only valid
  citations, exported to .docx and Markdown.
- Run the server locally with `EVOLAB_ALLOWED_HOSTS` and a simulated Access JWT in tests: two users cannot see
  each other's data; quotas enforced; delete works.
- `docs/deploy-cloudflare.md` complete and tested as far as possible locally (`cloudflared` quick tunnel).
- Sub-agent reviews (all four) + final full test run. Commit and tag `v0.1-pilot`.

---

## Milestone 2.5 (do BEFORE Milestone 3): catch-up list from the product reviews

Everything below was decided after Milestones 1–2 were planned. Do it as one session before Milestone 3, because
Milestones 3–5 build on it. Same rules as section 0 (integrity, tests, sub-agent reviews, live check on a copy).

### A. Housekeeping
- Review, test and commit the uncommitted doxorubicin–EF work (`dox_ef_model.py`, `dox-ef.js`, `playback*.js`,
  `evolab/data/dox_ef_*.json`, `docs/reviews/doxorubicin-ef.md`) as its own commit.
- Delete `design/backup-before-basket/` and any other Codex backup folders (git history is the backup now).
- PubMed search terms still keep filler words ("does", "worsen", "in mice"): build terms from the question's
  concepts only, and show the user the terms before searching.

### B. Data protection: moved to the final milestone ("Milestone 6" at the end of this file).

### C. "Study type" foundation (so doctors and researchers share one product)
- Add `study_type` to every project. Start with `lab_animal` (Mary) and `clinical_retrospective` (Adlin, built in
  Milestone 5). Leave room for `survey_population` and `prospective_clinical` later.
- One registry module `evolab/study_types.py` defines, per type: stage names and help text, vocabulary ("mice per
  group" vs "patients"), design template, reporting checklist (ARRIVE vs STROBE), allowed analyses, Reviewer 2
  rules, whether Simulate applies, and the default sensitivity flag.
- New-project onboarding: "What kind of study is this?" with big picture cards (Lab experiment · Study from patient
  records · coming soon: Survey / population study, Prospective clinical study).
- Milestone 3 analyses must read from this registry so Milestone 5 reuses them instead of copying them.

### D. Make the agent visible (the "agentic" part)
- **Orchestrator "Next step"** on every project: reads the project state and proposes the single next action with
  a reason ("2 papers disagree on day-28 EF. Want me to draft a design that tests this?"). The user approves;
  nothing locks a design, imports data or writes results without a click.
- **Virtual lab as an agent tool:** the agent can run what-ifs on the virtual mouse through the same validated API
  (only supported settings; results stamped SIMULATED) and report back in a short bubble.
- Every agent action is written to the project notebook (what it did, with which tool, what came back).

### E. Virtual mouse fixes found in review
- The main demo project shows "No forecast available" as the headline. Never end in a dead end: show the nearest
  supported settings as buttons ("Try day 27 (1 study)"), and explain in one sentence why day 30 isn't supported.
- Only one simulator panel per page (the Simulate page currently shows two stacked simulators).
- Replace the stock mouse photo with an illustrated mouse whose organ for the chosen outcome (heart for EF) lights
  up and animates with the predicted range during playback.
- Add a "How well does this model predict?" card from `docs/reviews/doxorubicin-ef.md` with the honest numbers
  (held-out study: error 12.9 EF points vs 16.5 for "no effect"; one external study only).

### F. Know page
- "Research opportunities (262)" is overwhelming. Show the top 5 with plain-English reasons and a "show all" link.
- Hide internal words (digest, fingerprint, comparison IDs, priority scores) behind a "nerd mode" toggle.

### G. UI redesign: "Gen Z, not AI-generated" (applies to every page, see section U)
- Fix every item in `docs/reviews/ui-audit-2026-11-23.md` (page-by-page list of broken flow and clutter), P1 first.

### H. Writing integrity (fold into Milestone 4A)
- **Originality check:** before export, compare each paragraph with the abstracts of cited papers and the
  project's own sources (word n-gram overlap and close paraphrase). Flag overlaps, suggest "rewrite in your own
  words + cite". Say plainly that this lowers, but cannot guarantee, a similarity-checker score (iThenticate/Turnitin).
- **Outline mode:** the AI proposes structure and key points; the researcher writes; the AI tightens. Default for
  Introduction and Discussion.
- **Authorship tracking** per paragraph: written by you / suggested by AI / AI-edited, kept in version history.
- Auto-generated **AI-use disclosure** statement matching what was actually used, and a journal-policy reminder.

### Done when
All tests pass, the onboarding cards work, the agent's
"Next step" works live on the cardio project, the Simulate page never dead-ends, and before/after screenshots of
Home, Know, Design and Simulate are in `docs/reviews/milestone-2.5.md`.

---

## U. UI direction: Gen Z coded, not "AI-made"

**Diagnosis (from the live review).** The home shelf has real personality (folders, stamps, lime/pink, ticker).
Every page after it falls back to the generic AI-dashboard look: dark slate panels, identical rounded cards with
thin borders, tiny uppercase labels, a vertical timeline of same-looking boxes, long grey jargon paragraphs, form
dropdowns as the main content, and "No forecast available" as a headline. That contrast is why it feels generated.

**Rules for every page:**
1. **One visual language.** Carry the folder/sticker/zine style from Home into every stage. Each stage owns a
   colour and a sticker: Ask = pink speech bubble, Know = yellow highlighter, Design = blue blueprint grid,
   Simulate = lime lab flask, Analyse = orange chart, Write = purple paper.
2. **Journey as a level map**, horizontal at the top of the project (like a game path), with the current stage
   bouncing. Replace the vertical list of identical cards.
3. **Headline first.** Each page opens with one big, plain sentence that says what we know ("In the one study we
   found, stress + doxorubicin lowered heart function by about 13 points"). Details go into "show the receipts"
   drawers. At most two lines of grey text per block.
4. **Evo, the agent, as a character.** A small avatar with a speech bubble on each stage gives the "Next step"
   (section D). This is what makes the product feel alive and agentic.
5. **Playful words, serious numbers.** Fun labels ("receipts" for sources, VERIFIED / INCONCLUSIVE / HONEST NULL
   stamps, "nerd mode"), but numbers, intervals and limitations are always exact and never joked about.
6. **Motion with meaning.** Stamp animation when a stage completes, a short celebration when a design is locked,
   the animated mouse in Simulate. Respect `prefers-reduced-motion`.
7. **Empty or blocked states are invitations** with one bright button, never a dead end.
8. **Type:** one chunky display font for headlines, a clean sans for text, mono only for numbers. Remove the tiny
   uppercase labels.
9. **Light "paper" theme** in addition to dark (researchers print and screenshot for slides).
10. **Phone check at 375 px** for every page.

**Done when:** a person who has never seen EvoLab can say what each page is for within 5 seconds, and the
before/after screenshots are reviewed by the researcher-UX sub-agent.

---

## Milestone 5 (≈25%): Clinical track for doctors (retrospective studies from patient records)

**Who:** a clinician who publishes retrospective chart-review studies. Her current way of working: pick a question
(e.g. "Is paracetamol use associated with liver injury?"), review patient records over about 3 months, collect
data with a Google Form, make graphs, compare with published papers, write the paper. Pain points: data
collection is manual, statistics are done by hand, and journals flagged plagiarism in her writing.
Reuse everything from Milestones 1–4 through the `clinical_retrospective` study type (section C). Simulate is
replaced by "Expected results from the literature".

### 5A. Ask and Know
- Ask uses PECO (patients, exposure, comparison, outcome) and a time window.
- Know reuses PubMed + ClinicalTrials.gov and adds extraction of **published rates** (e.g. % with liver injury
  among paracetamol users, with the study size), shown as a table she can compare against later.

### 5B. Design: the study protocol
- Protocol builder: inclusion/exclusion criteria, study period, exposure definition (e.g. dose thresholds),
  outcome definition (e.g. ALT > 3× upper limit of normal), comparison group, confounders (age, alcohol, existing
  liver disease, other liver-toxic drugs), primary and secondary analyses.
- Sample size for proportions and for comparing two groups, using the expected rate from 5A.
- Ethics fields: approval (IRB) number, consent waiver; STROBE checklist; lock with fingerprint like the lab track.

### 5C. Data collection (replaces the manual Google Form)
- From the locked protocol, EvoLab generates the **case report form**: fields, types, units, allowed ranges and
  a codebook. Offer both a built-in form page (one record per patient, keyboard friendly) and a Google Forms /
  spreadsheet template to download.
- Import Google Forms CSV/Excel. Validate: missing values, out-of-range lab values, impossible date order,
  duplicates. Show a fix-list.
- **De-identification on import:** drop names, hospital numbers, phone numbers and addresses; turn exact dates into
  days from the index date; cap ages at 90+. Rows stay on the machine and are never sent to any AI (test it).

### 5D. Analysis (reuses the Milestone 3 engine)
- Table 1 (patient characteristics by group), incidence with Wilson 95% CI, risk ratio and odds ratio,
  chi-square/Fisher, logistic regression with the prespecified confounders, before/after paired tests (e.g. ALT
  at baseline vs follow-up), Kaplan–Meier if time-to-event; a missing-data report.
- Figures: STROBE patient-flow diagram, group bar charts with CIs, box plots, a forest plot.

### 5E. Compare with the literature
- Her result next to the published rates from 5A in one forest plot, with a plain sentence on agreement or
  difference and the obvious caveats (single centre, different definitions).

### 5F. Write
- The Milestone 4 writer with a retrospective-study template, STROBE-ordered Methods, auto-suggested limitations
  (retrospective, single centre, confounding, missing data), originality check, authorship tracking and the AI-use
  disclosure (section H).

### 5G. Done when
- A clearly labelled **synthetic** dataset of 200 patients goes through the whole flow: protocol → form → import →
  de-identification → analysis → figures → draft.
- Tests prove de-identification works and that no patient row appears in any outbound AI request.
- Sub-agent reviews (integrity, statistics with a clinical-epidemiology lens, doctor-UX, tests).

**Later (not in this plan):** `survey_population` study type for public-health research (questionnaires,
weighting, prevalence) and `prospective_clinical`.

---

## Milestone 6 (last): Data protection

Done last, by the owner's choice. Until this milestone is finished, **no real lab data or patient data may be
uploaded** to any hosted EvoLab, and pilot users use demo or public data only. Also apply section 5C's
de-identification and "never sent to AI" tests if Milestone 5 skipped them.

- One switch `EVOLAB_AI_PROVIDER = openai | ollama | off`, read in one place; every AI call goes through it.
- **Public vs private rule, enforced in code:** only public text may go to OpenAI (the question, PubMed titles and
  abstracts, public trial records, the user's own design text). Uploaded lab data, CSV rows, patient data and
  measurements are **never** sent. Add a test that fails if any outbound AI request body contains uploaded rows.
- Per-project **"sensitive" flag** (on by default for clinical studies): forces `ollama` or `off` for that project.
- Per-project log "what EvoLab sent to AI": time, provider, purpose, size. Visible on the project page.
- Spending guard: daily call/token cap in settings; clear message when reached. Remind the owner to set a monthly
  limit in the OpenAI dashboard.
- Fix every outdated "local AI / never leaves your computer" sentence (`grep -rn "local AI\|never leaves\|Ollama"
  evolab/ui README.md`, about 13 places) so the wording is true for the active provider.
- Update section 4C (hosting): it still assumes Ollama on the server.

### Done when
All tests pass, including a test that fails if any outbound AI request contains uploaded or patient rows;
reviews written to `docs/reviews/milestone-6.md`.

---

## Reporting back after each milestone
Reply with: what was built, what the sub-agent reviewers found and how it was fixed, the test count, what was
verified live (with screenshots if possible), and an honest list of limitations and anything not done.
