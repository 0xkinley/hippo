# hippo

hippo runs a bounded computational research project on 8 × 8 handwritten digits. It plans candidate experiments, records evidence, replays the selected result in fresh workers, and compares research workflows on a separate task suite.

## Run the development workspace

Use Python 3.12 or 3.13 on macOS or Linux.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m hippo run
python -m hippo serve
```

Open [the local dashboard](http://127.0.0.1:8765/). The home page is a shelf of folders, one per study, stamped with its outcome (verified, inconclusive, no gain, rejected, stopped or in progress); opening a folder shows that study's dashboard. From there you can create projects, inspect experiment branches, activate a saved workflow, or download the evidence package. The local planner uses a fixed classifier objective and a library of typed interventions. The title and objective fields document the experiment. The default run uses 16 candidate trials, one baseline, three recorded seeds, and a 120-second wall-clock budget shared by research and workflow evaluation.

```bash
python -m hippo list
python -m hippo audit PROJECT_ID --replay
python -m hippo workflows
python -m hippo activate ordered-v1
```

Projects and the workflow registry are stored under `.evolab/`. Use `--root PATH` before the subcommand to change that location. An interrupted run can continue with `python -m hippo resume PROJECT_ID` while its original deadline is active.

## Hosted pilot

The pilot runs behind Cloudflare Access on an encrypted Linux VM. AI is off by default. Researchers can practise with synthetic lab files and clinical records. Private lab uploads open after the owner verifies the storage and each researcher accepts the consent card. Researchers can export their saved work or delete their account under **Account and data controls**. **Where your data goes** shows what each feature can send to AI. [Deployment and monthly recovery drill](docs/deploy-cloudflare.md) · [Monitoring](docs/monitoring.md)

To run the regression suites, install Node.js and prepare the pinned browser runtime. The backup tests encrypt and restore a temporary workspace. On macOS, `brew install age` installs both `age` and `age-keygen`. Local runs skip these tests with an explanation when either binary is missing. A missing binary fails the suite when `CI=true` or `EVOLAB_REQUIRE_AGE=1`. Set `EVOLAB_REQUIRE_AGE=1` in the CI test job.

```sh
python scripts/fetch_pyodide.py
python -m unittest discover -s tests
node --test tests/test_*.cjs
```

The Playwright layout suite opens synthetic clinical and lab projects at 375, 768 and 1280 CSS pixels in Paper and Dark. Install the pinned test dependency with Node.js 20 or later. Set `CHROME_BIN` to an installed Chrome or Chromium executable, or install Playwright’s Chromium as shown below.

```sh
npm ci --prefix tests/browser
tests/browser/node_modules/.bin/playwright-core install chromium
python tests/browser/layout.py
python tests/browser/layout.py --public-routes
```

## Reference run

Project `50cb36a64a4b` completed 16 candidate experiments. A 1-nearest-neighbor classifier with normalized ink intensity achieved **97.66%** held-out accuracy. The nearest-centroid baseline achieved **88.15%** on the same 242 test images. The paired 95% bootstrap interval for the gain was **+6.06 to +13.22 percentage points**. Validation and test predictions replayed exactly.

The adaptive search workflow improved mean held-out task accuracy by **6.97 percentage points** over the original order of interventions with four candidates per task. The registry promoted it after replay and per-task regression checks. These tasks use disjoint data from the research and development cohorts. They cover three transformations of the same dataset family, with some images shared across workflow tasks.

The [research report](.evolab/projects/50cb36a64a4b/report.md), [manifest](.evolab/projects/50cb36a64a4b/manifest.json), and per-trial evidence are included in the local project. The report records unsuccessful configurations alongside successful ones.

## Start a research project

**Next step** gives an immediate rule-based suggestion. **Ask Hippo** starts a background AI review when AI is enabled. In this release Hippo can ask the **Project summariser** to read the project and recommend a next action. Expand the nested activity feed to inspect steps and receipts. A proposed review note enters the notebook when the researcher clicks **Apply**. The existing single-call features, such as abstract screening, keep their own controls. [Agent configuration and replay checks](docs/ai-provider.md)

For clinical Analyse on a fresh checkout, first install its pinned browser runtime with `python3 scripts/fetch_pyodide.py` from the repository root. The analysis then runs in a dedicated worker in the browser. You can practise with synthetic chart records on the hosted pilot. Observed records require a locked approval or waiver, its date and the researcher’s attestation. Keep the original or downloaded de-identified CSV on your hospital computer. hippo saves only the result package after small-cell and complementary suppression. The default threshold is 5 and is configured with `EVOLAB_MIN_CELL`. Lab practice and public-source imports remain available on the pilot.

Choose **New research**, enter a question, and open **Ask**. Edit the population, exposure, comparison, outcomes, time frame and animal details. You can fill these in yourself or request an AI draft. Review the exact PubMed query before confirming.

**Know** runs PubMed retrieval, screening, abstract-based evidence extraction, a search for clinical trials with posted results, GEO series discovery, and a local OpenML catalog lookup. The activity panel shows each source's results, the paper being reviewed, and how many screening decisions and validated extractions hippo has saved. Expand a failed step to see the affected papers and the reason for each failure. You can pause the search and resume from saved work.

In **Screening decisions and citations**, use **Include in this review** to make an exception for an excluded paper or one flagged for full text. The entry keeps the original assessment and records the researcher decision. **Extract pending evidence with AI** processes the newly included paper when it needs extraction. **Undo inclusion** restores the original screening decision and removes that paper from the displayed evidence.

An evidence row keeps its validated findings when the abstract omits a sample size or the proposed count cannot be verified. Open the row to see its sample-size status and select **Extract sample size from full text** to check candidate counts against passages from the paper. If Know or an agent reaches the per-minute AI limit, the dashboard shows a countdown and the work resumes automatically. A daily or monthly spending limit stops the AI work.

**Research opportunities** orders comparisons by what to check next in the literature. Each priority explains the match to the reviewed abstracts and links the papers behind it. Open a comparison to see its reading plan. On a completed review, you can check off steps and return to them later. If a correction changes the comparison, its plan or its supporting citations, hippo displays the corresponding checklist for the revised evidence. Switch to the full matrix to inspect reported findings or focus on one outcome. An empty cell means the extracted abstracts contain no direct finding for those labels. Different labels can describe the same measurement or visit.

**Frame** starts from the evidence map. Shortlist and check research gaps, choose one, then compare and edit study briefs. Lock a brief to carry its question, outcomes and source into Design. The public health lens adds prompts for setting, population scale and equity.

**Design** starts from the locked brief. For a lab experiment, request candidate designs and review the groups, visits, outcomes, power assumptions and ARRIVE Essential 10 before locking. For a chart review, review the prefilled eligibility, study period and group definitions. After locking, you can review optional published rates or go straight to data collection. Later changes preserve the earlier versions.

**Simulate** compares the locked study with eligible mouse publications. Open **Publication measurements** to enter an exact figure or table, observation day, group means, animal-level standard deviations and counts, or a reported contrast. Each supported comparison shows its source and a 95% prediction interval. The app explains which settings or measurements prevent a forecast. When every group has enough evidence about both the effect and animal variability, a seeded run can export a CSV labelled **SIMULATED – virtual mouse**. Simulations and frozen forecasts are stored separately from real observations.

AI proposals for Ask, Know and Design use the configured provider. The gateway checks the question, relevant researcher text, public sources and eligible aggregate results for the requested feature. Raw lab and chart rows are excluded. Open **What Hippo shared with AI** on a project's overview to see its activity. Each research project lives under `.evolab/research/`. [Configure the AI provider](docs/ai-provider.md)

## Research your own data

In a development workspace, choose **Analyse a dataset** inside a project, or open the dataset flow from **or try an example**, to ask a question about a synthetic or public CSV (one row per case, a header row, and an outcome column with 2 to 20 values). hippo profiles the columns, skips IDs and free text, and drafts a plan before anything runs.

- a feasibility check that refuses questions the data can't answer (too few rows with the rarer outcome) and warns when results will be noisy;
- a leakage check that flags any column which alone predicts the outcome almost perfectly, usually because it was recorded after the outcome;
- a fixed split into training rows, practice (validation) rows and sealed final-exam (test) rows;
- a logistic-regression baseline, the ideas to try, the metric (AUROC for yes/no outcomes, balanced accuracy otherwise) and the success rule.

When AI planning is available, the planner can use the research question and eligible summary information. It restates the question, names columns it thinks were recorded after the outcome, orders the allowed ideas for this data and lists caveats. hippo validates its answer: unknown columns and ideas are dropped, and any failure falls back to the rule-based plan with the reason shown. A name check also flags columns such as discharge or length-of-stay fields. Findings from earlier verified studies on the same file are shown in the plan and move ideas that helped before to the front and ideas that hurt to the back. The model is asked once per draft; the approved plan is stored and reused rather than regenerated.

When the configured AI provider is available, it also runs the study as an agent. After every result it reads the practice scores and picks the next experiment from a menu of valid, untried moves (one allowed change applied to an experiment it has already seen), or decides to stop. The structured output schema restricts the answer to that menu, hippo validates it again, and an invalid answer is recorded and replaced by the rule search; after three failures in a row the rules finish the study. The agent has no tool for the final exam and never sees test scores; the verifier opens the sealed rows after the agent stops. Every step, including rejected moves, is saved in `agent-trace.json` and shown on the study page as the agent's notebook.

The agent can also invent up to three new features by writing code (switch this off with "let the agent invent features by writing code" in New research). It writes one function, `make_features(X, columns)`, which receives the predictor columns but never the outcome. The code is checked in layers before it touches real data: an allow-list that rejects imports, loops, comprehensions, `**`, underscore names and anything outside a short list of NumPy functions and array methods; execution with only `np` and a few safe built-ins in scope; property checks on made-up data (1 to 5 new columns, mostly finite values, deterministic, and row-independent, so a row's features can't use other rows such as the sealed final exam); and a separate Python process with a CPU-time limit and timeout. Code that fails any check is shown as rejected in the notebook and the rules choose that step instead. Approved code is saved as `features/<id>.py` in the evidence package, applied by the isolated worker in every run and replay, and flagged by Reviewer 2 when the winner depends on it. These checks cover safety and honesty, not scientific sense: a feature can pass and still be a poor idea, which is what the experiment and the final exam are for. Docker is not used for AI-written features yet.

Instead of uploading, you can ask the scientist to find data. It matches your question against a curated catalog of open OpenML datasets (diabetes, breast cancer, heart disease, liver and kidney disease, hepatitis, thyroid and a few non-medical sets) using keywords or the AI planner. When you request AI matching, the provider may receive the question. Nothing is downloaded until you pick a dataset. hippo then contacts openml.org only, refuses inactive, private or unlicensed datasets, caps the download at 64 MiB, and records the source, version, licence and citation in the plan, report and publication. Any OpenML dataset ID can also be entered directly. Outcome labels with stray quotes or tabs are cleaned, and every merge is listed in the plan. If the starting model is already near-perfect on practice data, the search is skipped and the study says so.

After the final exam, Reviewer 2 checks the whole study before anything enters memory. Rule checks always run: flagged leakage columns still in use, a failed replay or a "verified" label whose interval includes zero block the study; near-perfect scores, few rare cases in the final exam and a large drop from practice to final exam are major concerns; many comparisons on a small practice set, heavy missingness, rare outcomes and studies about people without a subgroup check are minor ones. When the configured AI provider is available it adds a written critique and a suggested next study, and it can make the verdict stricter but never more lenient. A rejected study keeps its results out of memory and can't be published; "accept with caveats" attaches the caveats to its memory entries and the paper. The review is saved as `review.json` and shown on the study page.

The plan gets a fingerprint when you approve it, and the run refuses to start if anything changed. Each idea runs in a fresh, isolated Python process that receives practice rows without their labels. The winner is tested once on the sealed rows with a paired bootstrap interval, then re-run to confirm identical predictions. A gain counts as verified only when the interval stays above zero; otherwise the study reports "inconclusive" or "worse". The uploaded file stays in `.evolab/research-data/` and is identified in reports by its SHA-256 hash; it is not included in evidence or publication packages. Continuous outcomes are not supported yet.

## Combine your data with open data

In **New research**, add public OpenML datasets to the data basket. Development workspaces can also attach synthetic or public CSVs. Pick the development source and outcome. Review the shared column and label mappings, edit them if needed, and confirm before drafting the plan. Unmatched predictors are omitted across all sources. The plan records source hashes, licences, conversions and possible unit differences. Values keep their supplied units.

hippo searches on the development source alone. Once it locks a winner, it scores and replays the winner and baseline separately on each external cohort. The dashboard, report and manuscript show the paired 95% intervals. A reproducible result can still fail to transfer. Study files stay in the workspace. An OpenML download starts when you choose a dataset.

The four heart-disease catalog entries are Cleveland **194** (303 rows), Hungary **231** (294), Switzerland **1513** (123) and Long Beach VA **1512** (200). The Swiss release contains 13 columns including its outcome. For a comparison with a numbered release, the suggested shared predictors are age, sex and chest-pain type. The basket proposes binary disease labels with 0 as absence for Cleveland/Hungary and 1 as absence in the numbered releases. The confirmation screen shows each conversion. [Original UCI data and codebook](https://archive.ics.uci.edu/dataset/45/heart+disease).

From a completed binary AUROC study with a replayed winner, choose **Test across hospitals**. Select the sources, review their outcome codes and predictor mappings, then lock the protocol. **Repeat and combine** refits the selected model and baseline in each source, checks the original split, and combines five-fold held-out gains using random effects with I². **Pool and hold out each hospital** trains on the remaining sources in turn and gives each held-out source equal weight. **Compare both designs** pairs the results on the same patients. The dashboard shows how each hospital did, how uncertain the gains are, and how much ranking survives a within-hospital shuffle. The follow-up uses the original model settings without a new search.

## Review the published evidence

A research question can start a literature review. hippo saves a search protocol and searches PubMed when you ask. You can screen papers yourself, or ask the configured AI provider to screen titles and abstracts against your eligibility criteria. Papers awaiting a decision remain visible when AI is off or its budget is exhausted. Each decision records who made it. AI screening flags papers without abstracts for full-text review. A generated summary cites only the included papers supplied for that summary. You can also look up trials with posted results on ClinicalTrials.gov and add a trial by its NCT ID. hippo shows the published group results.

## Scientific memory

hippo keeps a persistent memory of findings across studies. A finding enters memory only when its study completed and its predictions replayed exactly. Each entry links to its evidence file and checks that file against the SHA-256 hash in the study manifest. When a later study reproduces a finding, the entry counts it as a replication. Failed experiments and inconclusive results are kept alongside wins. The dashboard shows memory on **The scientist** and **Memory** pages, and on each study under "what it already knew".

## Publish a verified study

The hosted pilot supports downloadable publication packages. Direct Zenodo draft creation is disabled there.

The **Publish** page turns a verified study into a citable package: `paper.md` (a manuscript draft that includes negative results and limitations), `CITATION.cff`, Zenodo metadata, and the full evidence bundle. Authors must be people; hippo is credited in the methods. Studies that did not replay exactly cannot be packaged.

To get a DOI, create a Zenodo personal access token with the `deposit:write` scope and start the dashboard with it:

```bash
ZENODO_TOKEN=your-token python -m hippo serve
```

For the built-in digits benchmark, hippo can reserve a DOI and send the confirmed evidence package to an **unpublished draft** on the Zenodo sandbox. Other study bundles can contain individual predictions and are available as private downloads. Manuscript deposits include approved text and attribution. Per-animal plots remain in the author's own exports. Set `ZENODO_URL=https://zenodo.org` to use production Zenodo. Review the draft on Zenodo before publishing it.

## Use the upstream Harness² adapter

```bash
python -m pip install -r requirements-harness2.txt
python -m hippo run --harness2
```

The pinned upstream core runs Propose–Probe–Compose using a deterministic policy proposer and actual classifier probes on the development partition. The adapter passes the resulting policy to hippo’s held-out promotion gate. Each workspace records one holdout decision for the suite. The adapter can also repeat development selection for a saved project without accessing the holdout.

```bash
python -m hippo harness2-development 50cb36a64a4b --output .evolab/harness2-replay
```

The upstream development replay for the reference run also composed the adaptive policy. Its [recorded comparison](.evolab/harness2-development/comparison.json) includes the proposal and composition trace. [Harness² upstream](https://github.com/google-research/harness2/tree/6868817518876de8fd170c6a8354daca273b6191).

## Developer experiments with EvoScientist

On a developer machine, set `EVOLAB_DEV=1` before running EvoScientist. Its model calls go through the same AI gateway as dashboard calls. The model may propose up to three single-change hypotheses. hippo validates those proposals before it runs experiments. See the command's options with `python -m hippo run --help`. Use only public or synthetic data in developer experiments.

### Import previously generated proposals

The proposal handoff also accepts checked baseline interventions as JSON. To use a previously generated proposal set, save its JSON array as `proposals.json`.

```bash
python -m hippo run --proposals proposals.json
```

Each imported entry contains a `config` object and optional `rationale`. For example, `{"config":{"classifier":"knn"},"rationale":"Local examples will preserve handwriting variation."}`. hippo checks the configuration and executes its trusted implementation. The reference run generated its own proposals with the local search policy. [EvoScientist upstream](https://github.com/EvoScientist/EvoScientist).

## Workers and scope

The default worker is a fresh subprocess for bundled experiment code. It receives a minimal environment and a validated configuration. Docker adds a read-only filesystem, disabled networking, and container CPU and memory limits.

```bash
docker build -f Dockerfile.worker -t evolab-worker:local .
python -m hippo run --executor docker
```

### Generate experiment code

In an enabled developer workspace with Docker available, build the image above, then run:

```bash
python -m hippo run --executor docker --generate-code --evoscientist qwen3:4b
python -m hippo audit PROJECT_ID --replay
```

EvoScientist selects from supported NumPy implementations for pairwise distance, ridge coefficients, and neighbor voting. hippo generates one Python estimator module from those choices. Synthetic cases check it against the reference algorithms before hippo spends any candidate slots. The model can revise its choices using the synthetic check output within the same project deadline. Each candidate runs its own configuration with the accepted module, while the baseline uses the reference estimator. Feature preparation, split selection, and scoring run on the host. Every seed gets a fresh container with training labels and shuffled evaluation features streamed on stdin. Evaluation labels, dataset files, and the Docker socket stay outside it.

The container runs as an unprivileged user with a read-only root filesystem, no host mounts, and networking disabled. Each container attempt is limited to 0.33 CPU cores, 256 MiB memory, 24 processes, 25 seconds, and 128 KiB of output. A timed-out seed can retry once within its candidate slot and the project deadline. The 16-candidate, 120-second project budget includes both model calls. Replay uses the saved Python and the recorded local Docker image ID.

The research platform covers a single built-in ML workload, uses an on-disk registry, and has no paid model dependency. The broader roadmap includes live literature retrieval, ResearchGym and PaperBench, and hosted multi-user infrastructure.

Dataset attribution and checksum appear in the [data notes](evolab/data/README.md).

## Compare frozen workflows on unseen tasks

Place the original UCI `optdigits.tra` file and the Fashion-MNIST
`t10k-images-idx3-ubyte.gz`, `t10k-labels-idx1-ubyte.gz`, and `LICENSE`
(saved as `fashion-LICENSE`) in the input directory. The comparison freezes
the task subsets before either workflow searches them:

```bash
python -m hippo compare-workflows --inputs PATH_TO_INPUTS \
  --output .evolab/benchmarks/new-comparison --optimized adaptive-ef60da7a
python -m hippo audit-comparison .evolab/benchmarks/new-comparison --replay
```

The original workflow defaults to `ordered-v1`. Both arms use one shared
EvoScientist-generated estimator and the same pinned Docker image. Each arm gets
16 candidates and 120 active seconds per task. Code generation and synthetic
checks are charged equally. The report includes paired test accuracy, exact
replay, per-task intervals, and the result of applying the existing workflow gate.
The comparison runs the saved policies as fixed inputs.

[UCI optical digits data](https://archive.ics.uci.edu/dataset/80/optical+recognition+of+handwritten+digits) · [Fashion-MNIST data and license](https://github.com/zalandoresearch/fashion-mnist).
