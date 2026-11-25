# Milestone 6 review

## 6.1 · Data protection in the hosted pilot

The hosted pilot accepts demonstration and public data. Clinical import and clinical synthetic practice are both closed on the host. The pilot message points to the available synthetic lab practice tour. Browser processing, small-cell suppression and retirement of the development-only clinical storage path belong to 6.2. Hosting migration, encrypted-disk verification, backups and the full privacy page belong to 6.3.

### What happens to each class in this build

| Class | Origin, permitted destination and current handling |
| --- | --- |
| Public | Catalogs and literature services supply source records. A private workspace can cache them. On request, the provider can receive relevant public material in delimited data blocks. |
| User text | Researchers create questions, protocols and drafts in their account. The requested feature can send the relevant text to the configured AI provider. Approved literature search terms go to the selected public search service. |
| Lab rows | The hosted pilot blocks direct uploads. In development, the lab pipeline stores confirmed files privately and derives statistics. Individual measurements, identifiers, example cells and allocation keys have no AI permission. |
| Lab aggregates | The workspace stores analysis outputs. The gateway allows relevant summary statistics after inspection. Downloadable per-animal plots can encode individual measurements. The remote manuscript deposit omits figures, including Word-embedded figures. |
| Patient rows | Hosted clinical intake is closed. 6.2 will process records in browser memory and remove the old local server intake and saved row files. The gateway refuses patient rows in all modes. |
| Patient aggregates | The policy permits suppressed results. There is no hosted clinical result producer in 6.1. Existing clinical manuscripts use templates with no AI calls. |
| Account | Signed Access identity selects the private workspace. The owner usage view reports a hash, day, calls and estimated spend. Neither account data nor feedback is an allowed AI part. |
| Secret | Credentials and the audience tag come from the server process environment. Credentials are used only for their designated transport and authentication. They are excluded from AI input and audit records. |

The signed-in researcher can read their workspace. The service operator has filesystem access. Project deletion removes its files, upload hashes, AI audit and linked research records. Account deletion also removes workspace-level feedback and usage files. The hosting root retains a separate usage ledger keyed by hashed account identity so deleting a workspace cannot reset its spending cap. The owner usage endpoint requires an authorized Access identity. Server deletion cannot remove a person's earlier downloads or copies they approved for publication. Provider retention depends on the owner's account controls. [Provider setup and retention](../ai-provider.md)

### Outbound destinations

| Exact host or deployment-selected origin | Why EvoLab uses it |
| --- | --- |
| `eutils.ncbi.nlm.nih.gov` | PubMed search and citation fetch, GEO search and series summaries. |
| `pubmed.ncbi.nlm.nih.gov` | Public PMID record pages. |
| `www.ncbi.nlm.nih.gov` | Public GEO accession pages. |
| `clinicaltrials.gov` | Public trial search and lookup by NCT identifier. |
| `www.informatics.jax.org` | Refresh the public MGI mouse–human orthology report. |
| `www.openml.org`, `api.openml.org` | Fetch public dataset metadata and CSVs by numeric ID. The owner explicitly approved both. Requests are HTTPS GETs with fixed paths and no body or search text. |
| `api.openai.com` | OpenAI Responses endpoint when selected. |
| Exact host from `AZURE_OPENAI_ENDPOINT` | Alternative Azure deployment selected by the owner. The gateway binds credentials to that configured origin. |
| `zenodo.org`, `sandbox.zenodo.org` | A researcher-confirmed transfer to the selected private draft deposition. The hosted pilot keeps remote deposits disabled. |
| Exact team host from `EVOLAB_CF_ACCESS_TEAM_DOMAIN` | Download public signing certificates from the configured Access issuer's certs path. |

EvoLab validates the destination, method and URL before connecting and checks redirects before following them. Credentialed requests refuse redirects. Evidence users can save a full-text citation and locator without a publisher fetch, so no publisher or PMC wildcard is needed. External links a researcher opens to read a source are distinct from scripts, styles, fonts and automatic app requests. The developer provider has a separate loopback-only exception gated by developer mode and barred from hosting.

### Conflicts resolved during implementation

- The older prediction planner included a sample from each uploaded column. Prediction prompts now select column names, types, missingness and approved summaries. Uploaded categorical labels are omitted from class counts and one-hot predictor names. The review prompt receives aggregate scores and counts, without filenames or old generated feature code.
- The policy table permits a researcher's private text for the action they requested. The gateway receives typed parts, the authenticated workspace and request context, including work that continues on a background thread. Loading a project or opening its audit drawer does not call the provider.
- Refusals record only the triggered rule and data classes. A successful call records metadata and the SHA-256 of the transmitted JSON. No credential, rejected excerpt or full payload belongs in the audit. Environment configuration replaces the old repository-local key lookup.
- The lab intake takes salted hashes from the latest confirmed upload. Identifier matching protects AI calls. Search protection also covers uploaded cell values, including measurements. An older workspace lacking a required index fails closed. No patient records are used to build these indexes.
- Development prediction CSVs can predate projects or be reused by several projects. Their first AI or literature action builds a private index of salted hashes from each original CSV. All projects in that workspace check it. The search proceeds when its terms contain no indexed values. A damaged upload or full workspace blocks dispatch until the user restores the original file or frees space and retries. Verified OpenML tables carry public source metadata bound to the file digest and need no private index.
- Full-precision statistics in a generated Results paragraph can resemble identifiers. The wording assistant keeps matching verified statistics locally, sends placeholders and checks the restored text against the original and pinned analysis. Researcher-entered text receives the ordinary identifier checks.
- Researchers can screen saved papers and enter source-linked evidence when AI is off or capped. Pending papers keep their status until someone screens them. If synthesis or design generation uses a subset of references, citations are checked against the supplied subset and the interface reports how many papers it covered.
- Legacy study archives may contain row-level predictions. Remote evidence-bundle deposits are restricted to the built-in public digits benchmark. Manuscript deposits can send the text and attribution the user approved. Local author exports retain their figures.
- The plan's older local-model and deployment statements describe earlier milestones. The operational README, dashboard and hosting instructions now describe the pilot. Historical milestone reviews and the owner-edited lifecycle plan were preserved.

### Threat coverage at this checkpoint

| Threat | Evidence and remaining work |
| --- | --- |
| T1 · Clinical intake | Signed Access fixtures reject the old upload routes, and the hosted clinical screen offers no import. The browser journey and local-data migration remain in 6.2. |
| T2 · Rows and identifiers sent to AI | Gateway, upload-projection and full lab journey tests inspect actual request content. Typed classes, shape checks, identifier checks and hashed canaries run before dispatch. |
| T3 · Instructions in sources | Fetched text is delimited and escaped. The provider has no network tools. Returned JSON is schema-validated, filtered and checked by the requesting feature. Egress tests exercise the permitted clients and blocked redirects with sockets patched. |
| T4 · Account isolation | Signed Access tests cover workspace separation and owner authorization. The owner view shows hashed identities. |
| T5 · Storage compromise | Env-only credentials and the hosted upload gate apply now. Disk encryption and backup verification are deployment work. |
| T6 · Script tampering | Header and asset tests check CSP, same-origin loads and the absence of external executable assets. The Pyodide bundle belongs to 6.2. |
| T7 · Runaway spend | Gateway tests cover concurrent reservations, individual daily and global monthly budgets, the rolling rate limit and UTC boundaries. Feature tests verify the fallback is usable. |
| T8 · Data loss | Backup and restore verification belongs to 6.3. |
| T9 · Small clinical cells | No clinical pipeline is enabled in the hosted pilot. Suppression and parity tests belong to 6.2. |
| T10 · Ethics approval | Observed clinical intake stays unavailable. The approval and attestation gate belongs to 6.2. |
| T11 · Misleading wording | UI copy and hosting docs reflect the hosted pilot. The policy-driven disclosure page belongs to 6.3. |

### Review findings

| Perspective | What was checked and changed |
| --- | --- |
| Integrity | Traced literature decisions, citations, drafts and downloads to their sources. A refused repeat of an unchanged literature review preserves the previous synthesis and attribution. Changed evidence invalidates both. Remote manuscript packages exclude scatter plots with individual measurements, including plots embedded inside Word files. |
| Statistics | Confirmed that analysis methods, power calculations and locked inference did not change. A provider-boundary test preserved the exact p-value after a wording edit. A synthesis using 20 of 23 included papers now discloses its coverage, drops unsupported citations and omits review-wide gap claims. An unavailable provider leaves unresolved evidence visibly unverified. |
| Researcher experience | The hosted clinical page names the next update and directs practice to the available synthetic lab tour. The project drawer distinguishes a blocked request, a provider response and unconfirmed delivery. It labels reserved token counts separately from provider-reported usage. Manual screening, evidence entry and template drafting remain available when AI is off or capped. |
| Tests | Inspected the gateway, outbound clients, headers, signed account isolation and full lab journey. Added regression tests for cross-feature private text, misleading legacy project selections and pre-existing development prediction uploads. The recorded journey includes a successful AI request after upload, so its zero-canary result covers an active provider path. |

### Verification

All **354 Python tests** and **119 JavaScript tests** passed. The complete Python suite also passed with a socket and DNS guard that recorded **zero unmocked outbound attempts**. All application JavaScript files passed `node --check`. The tests used synthetic data, injected provider responses and signed Access fixtures. No paid provider, live Cloudflare tenant or external deposition was used.

The lab journey ran Ask, Know, Design, Run kit, Analyse, Write and manuscript export. It inspected provider request bodies and public-source requests for synthetic identifiers and numeric measurements. Separate tests exercised cost reservations across concurrent jobs, daily and monthly UTC boundaries, allowed and blocked redirects, error redaction, API and download caching, same-origin assets, and cross-account access. [Gateway tests](../../tests/test_ai_gateway.py) · [Egress tests](../../tests/test_egress.py) · [Lab journey](../../tests/test_lab_egress_journey.py) · [HTTP protection](../../tests/test_web_protection.py)

Headless Chrome opened the hosted build on loopback using a temporary copy of the workspace, a synthetic signed owner and AI disabled. At 1280 px the project drawer displayed the refusal, lab upload controls were closed and the owner could open daily usage. At 375 px in dark mode the hosted clinical notice and practice-tour link fit without horizontal scrolling. DevTools recorded only same-origin HTTP traffic, the page received the expected CSP and no uncaught browser errors appeared. Two-account isolation was verified separately by the signed HTTP suite. [Project AI drawer](milestone-6/ai-activity-desktop.png) · [Hosted clinical notice on a phone](milestone-6/hosted-clinical-phone-dark.png)

### Limits and owner decisions

Browser extensions can read the page. Even aggregate results can reveal sensitive information in very small studies. The pilot remains limited to demonstration and public data. Select the provider and processing region, verify its retention controls, set its billing limit and confirm the pilot Access membership before enabling paid AI. The institutional and legal review, backup keys, retention policy and restore drill remain open for hosting readiness.

## 6.2 · Patient records in the browser

Clinical Analyse now accepts a CSV, XLSX, manual entries or a browser-generated 200-record practice cohort. The hosted path uses the same worker and disclosure rules for observed and synthetic records. The researcher can correct validation errors, compare exact and protected results, save the aggregate package and generate a manuscript. Forget and leaving the clinical page terminate the worker. The local CSV download can be re-imported, including its relative dates and top-coded ages.

| Data | Where it travels and who can read it | Retention |
| --- | --- | --- |
| Chart file, manual values and corrections | The selected file buffer moves from the page to a dedicated Pyodide worker. Identifiers in unplanned columns are discarded. Duplicate checks use a keyed token for the temporary record code. | Worker memory for this tab. The researcher controls the original file and any explicitly downloaded de-identified CSV. |
| Exact results | The worker returns an exact aggregate view to the page, labelled “Visible only to you in this tab. Not saved.” | Cleared on Forget, navigation or tab close. Browser storage contains only ordinary interface preferences and cached application assets. |
| Locked protocol, ethics decision, per-project salt and threshold | The signed-in researcher's workspace sends these to its own page. The worker computes an HMAC-SHA-256 over canonical de-identified rows. | The workspace retains the random project key. A result carries its keyed digest so a re-import can be recognised. |
| Protected results, figures and ethics attestation | The browser posts one fixed-schema package on Save. The server revalidates it against the current protocol and configured threshold, checks the SVGs against its own rendering, and stamps an observed result with UTC time, account hash and protocol fingerprint. | In the owner's project until deletion. Write, downloads and figure renderers read the verified package. Methods and exports include the attestation. |

### Disclosure and ethics

The default threshold is five. Counts 1–4 receive `<5` wherever that range can safely be shown. A second cell or total is protected when subtraction would reveal the primary cell. When even the range of a total would reveal one of its parts, the total is labelled “withheld.” Shared totals are checked across Table 1, missingness, outcome groups, complete cases and survival intervals. Rates and their intervals are omitted where an input count is protected. The follow-up below records the additional limits on effects, p-values and linked counts. Continuous summaries use median and IQR, rounded to three significant figures. Formal disclosure protection across repeated or overlapping studies remains a limitation. Choosing a threshold of two makes the label `<2` identify one person.

Saved survival curves use whole-week bins, widened for long protocols. Follow-up beyond the planned grid goes into a final open-ended interval. A protected outcome, risk set or interval withholds the affected group’s entire probability curve, including its earlier points. Exact event days stay in the tab.

Observed records require a locked approval with committee and reference, or a waiver with reference. Both require an approval date and the researcher's attestation. The server verifies eligibility and stamps the signed-in identity itself. Historical “exempt” selections require an explicit qualifying amendment before a new observed analysis. Synthetic practice remains available with a pending ethics decision.

### Migration on startup

Before opening the HTTP listener, the server removes legacy `clinical-data/` directories from the local workspace and hosted account workspaces. It reports counts without opening row snapshots or logging filenames. A verified historical analysis can survive as a suppressed aggregate archive. Unknown, row-shaped, tampered or individual-time analyses are discarded. Archives carry their original protocol provenance. They cannot supply a new browser fingerprint or ethics receipt. Old analyses are removed from the active catalog and associated drafts are detached from Write. Existing authors' draft files are preserved. A new analysis requires the researcher to choose the source file again. The migration is idempotent. Verification ran against temporary workspaces and a temporary copy of the development workspace. [Migration tests](../../tests/test_clinical_migration.py)

### Review findings and fixes

| Perspective | Finding and verification |
| --- | --- |
| Integrity | Arbitrary image bytes or SVG text could carry rows past a table-only validator. The package permits only the figure slots defined by the protocol and requires an exact match to the canonical aggregate rendering. Saved envelopes have digests. The server checks project ownership and protocol provenance on reads and exports. [Package tests](../../tests/test_clinical_results.py) · [Two signed accounts](../../tests/test_clinical_accounts.py) |
| Statistics | A visible total of six, a primary cell below five and a complementary cell known to be at least five disclose a count of one. Linked small totals can do the same across views. The producer and validator now check the possible range of each hidden count across linked partitions. The tests include these cases, incomplete adjusted estimates, overprecise continuous summaries and weekly event/risk counts. [Suppression tests](../../tests/test_clinical_results.py) |
| Researcher experience | The worker and page both gate observed records, the form shows row and field corrections, and the local CSV can reproduce the saved fingerprint. The screen distinguishes results the researcher can keep locally from results shared on Save. Screenshots cover Paper and Dark at 375 and 1280 px. [Phone, Paper](milestone-6/clinical-375-light.png) · [Phone, Dark](milestone-6/clinical-375-dark.png) · [Desktop, Paper](milestone-6/clinical-1280-light.png) · [Desktop, Dark](milestone-6/clinical-1280-dark.png) |
| Tests and deployment | Browser traffic capture attaches to each worker before execution. The fixture separately inspects HTTP bodies at ingress, provider and public-source requests, account files and server logs. The runtime is self-hosted, hash-pinned and reproducible. Precompiling public Python code addressed a 5.6-second repeat initialization. The release omits openpyxl, so the build verifies and vendors its upstream universal wheel and XML dependencies. [Runtime provenance](../pyodide.md) · [Browser harness](../../tests/browser/clinical.py) |

### Verification

All **373 Python tests** and **123 JavaScript tests** passed. The application bundle rebuilt byte for byte. A second build from the verified Pyodide release and cached upstream wheels reproduced the entire vendor SHA-256 manifest, including the precompiled runtime assets.

Headless Chrome ran against a temporary copy of the workspace over HTTPS with a signed Access fixture. The journey covered Ask with a fixture provider, Know with fixture public sources, protocol lock, chart-pull materials, Analyse, Write and ZIP export. The browser corrected a planted error in a 200-record CSV, saved observed results, downloaded and re-imported the de-identified CSV, confirmed the matching HMAC, then generated and saved a different synthetic practice cohort. All **106 HTTP requests** were same-origin. The **eight POST bodies**, including the two results submissions, carried no chart canaries. No chart canary appeared in the provider requests, public-source requests, workspace files, server log or browser storage checks. Forget terminated the worker. Browser and native Python matched for counts before suppression, Table 1, RR, OR, aOR, intervals, p-values, paired changes, survival and the protected package. Float comparisons used an absolute tolerance of `1e-9`. [Captured request paths, methods and body sizes](milestone-6/clinical-network.json)

| Measured in Chrome on the verification machine | Result | Target |
| --- | ---: | ---: |
| First worker initialization | 2.44 s | ≤20 s |
| Fresh worker using cached assets | 2.30 s | ≤3 s |
| Locked analysis, 200 records | 0.07 s | ≤3 s |
| Locked analysis, 20,000 records | 1.63 s | ≤15 s |

The worker reported ready only after it had loaded the scientific modules. Analysis timings include the dataset HMAC, exact statistics, suppression, figure creation and package validation. Two separate signed identities tested isolation of the saved result, figure, statistics, Write and export routes. This session used synthetic charts throughout and made no deployment or migration against the live pilot. Browser extensions, local downloads and disclosure across overlapping cohorts remain relevant to an institution deciding whether to permit this workflow.

### 6.2 follow-up · Inference from estimates and runtime distribution

**Outcome disclosure.** For 30 records per group, the previous package’s risk ratio of 0.25 and 95% CI of 0.078408–0.797109 recovered exactly three exposed events and twelve comparison events. The new regression enumerates candidate event pairs against the saved group totals. It reproduces the unique answer for the old interval, then compares every released aggregate and SVG for the new package. Ten pairs match the new package, spanning all four possible small exposed event counts. The original records and exact estimates stay available in the Analyse tab. [Reconstruction and validation tests](../../tests/test_clinical_results.py)

**What the server accepts.** Version 2 removes exact risk ratios, odds ratios, confidence intervals and p-values when any primary outcome cell is protected. The saved comparison may report a direction and one of four p-value bands, `p<0.001`, `p<0.01`, `p<0.05` or `p≥0.05`. The browser and server check which candidate tables share each combination. When a band or direction would identify a protected count, it is withheld. For example, with group sizes of 10 and 12, only one compatible table has p<0.05. The server rejects that band. A bounded search withholds signals for large candidate sets. With a threshold of two and a single group of two people, the same package contents are released for zero, one or two events. Date availability, survival counts and pooled model event margins are withheld with a protected primary table. Independent margins are suppressed separately so a matching baseline count cannot act as a clue.

Adjusted estimates are checked against complete-case counts, exclusions and confounder margins. Paired changes are checked across the Holm-adjusted family. When the primary table is protected, secondary estimates and their bands are withheld together. A protected survival curve contributes no exact probability or downloadable curve for the affected group. Ordinary reportable outcomes retain their numerical estimates and intervals. [Package rules](../../evolab/clinical_results.py) · [Tests for adjusted, paired and survival effects](../../tests/test_clinical_results.py)

**Write and existing results.** The shared manuscript identifies the protected comparison and provides an author placeholder. Write opens in a second tab so the researcher can fill a private Markdown copy or downloaded Word document from Analyse. The server generates its exports from the protected package. At startup it upgrades previous browser packages and aggregate archives, updates the corresponding manuscript text and revision history, and reopens affected drafts for review. Existing run IDs and ethics receipts survive the upgrade. If old suppression masks could identify an outcome through a baseline count, the upgrade withholds all counts and estimates. The researcher can re-open the original file in Analyse to produce a fresh summary. Detached author files from the pre-browser migration have no verified source package and stay outside Write. Previously downloaded copies remain with their owners. [Migration tests](../../tests/test_clinical_migration.py) · [Manuscript and export tests](../../tests/test_clinical_manuscript.py)

**Release build.** Git now tracks a 3,157-byte SHA-256 manifest for the Pyodide distribution. Run `python3 scripts/fetch_pyodide.py` before deployment. The `--verify-only` option checks a prepared release offline. A fresh build from the pinned upstream archive and three cached wheels reproduced all 27 assets. Verification rejected a one-byte change. The installed runtime occupies about 93 MiB and continues to be served from the pilot’s origin. The earlier Git commit still contains the original runtime. [Pinned manifest](../../evolab/pyodide-0.29.4.manifest.json) · [Build instructions](../pyodide.md) · [Deploy guide](../deploy-cloudflare.md)

**Verification.** All 386 Python tests and 124 JavaScript tests across 14 files passed. The final worker passed the signed HTTPS Chrome journey, including browser/native parity, observed and synthetic saves, and export. Capture recorded 114 same-origin requests and 10 POST bodies. The exact sparse confidence limits, odds ratio and p-value were absent from those submissions, server logs and fixture workspace files. Canary checks passed. Worker initialization took 2.41 seconds cold and 2.32 seconds warm. Analysis took 0.07 seconds for 200 records and 1.72 seconds for 20,000. The run used generated charts and a temporary copy of the development workspace. [Browser capture and parity harness](../../tests/browser/clinical.py) · [Two-person cohort regression](../../tests/test_clinical_threshold_two.py)

## 6.3 · Private lab workspaces and pilot operations

The signed Linux pilot can accept private lab measurements once the operator verifies encrypted storage and the researcher records consent. **Use practice data** opens a seeded synthetic project without recording consent. The server checks eligibility and consent before reading the upload body. General-purpose prediction uploads remain closed on the host because those routes could also accept patient records. The Mac guide is for synthetic demonstrations. [Account controls and signed-request tests](../../tests/test_account_controls.py) · [Consent UI tests](../../tests/test_lab_ui.cjs)

### Data flow and retention

The app reads all eight classes from the same policy as the AI gateway. The consent card, clinical Analyse and footer link to **Where your data goes**, where the researcher can also open the AI activity for their project. The privacy notice reports the configured provider and installation mode. Both the notice and terms carry a visible `TODO(owner/lawyer)`. [Data policy](../../evolab/data_policy.py) · [Chrome screenshot of the policy page](milestone-6/data-flow-6.3.png) · [Privacy notice](../../evolab/ui/privacy.html) · [Pilot terms](../../evolab/ui/terms.html)

| Data class | Origin, destinations and readers | Removal |
| --- | --- | --- |
| Public research | Public sources or the researcher supply material. The project stores its copy. AI features may use it. | Project or account deletion removes EvoLab’s copy. Public source material remains at the source. |
| Research questions and drafts | The researcher enters text into a private workspace. The selected provider can receive text for the requested feature. | Project or account deletion. Provider retention follows the owner’s account settings. |
| Lab measurements and allocation keys | Confirmed measurements, mappings and filename metadata go from the browser to the private encrypted workspace. The run kit creates allocation files there. The researcher and authorised operators have access. Row data and keys are excluded from AI. | Live project or account deletion. Original spreadsheets and any exported keys stay with the investigator. |
| Lab aggregates | Analysis produces group results in the private project. The researcher can download them and request AI features using aggregate results. | Live project or account deletion. |
| Patient records | The researcher opens or enters records in the browser worker. Rows and exact protected estimates stay in that tab. | Forget or close the tab. The researcher controls original files and local downloads. |
| Clinical aggregates | The tab sends a suppressed result package. The project stores it and permitted AI features may use its protected summaries. | Live project or account deletion. |
| Account | Cloudflare supplies the signed email. EvoLab stores it with first/last seen and lab consent times. Feedback and workspace AI activity belong to the account. Operational access records use its hash. | Account deletion clears the profile, workspace and per-account spending entries. The separate access journal has a 14-day retention target. Cloudflare manages its own sign-in logs. |
| Service credentials | The operator provisions service environment files and the tunnel credential outside the workspace. Only the designated service and authorised operators use them. | Rotate or revoke at the source and remove from the host and operator secret store. |

Deleting a project removes its live files immediately. **Download all my data** builds a ZIP with a README, account record and saved workspace, including confirmed lab data, results, notebooks, drafts, AI activity and feedback. The allocation key and dose worksheet can both reveal treatment assignments. Each requires investigator confirmation and a notebook receipt, including when exported together in an account ZIP. The ZIP can be created when the researcher is at quota. **Delete my account** requires typing `DELETE ALL`, finishes interrupted erasure before reopening the account, and starts the next sign-in empty. Only anonymous monthly spend survives to enforce the pilot-wide budget. This supersedes the 6.1 per-account ledger retention. [Signed export and erasure tests](../../tests/test_account_controls.py) · [Investigator download tests](../../tests/test_web_protection.py)

Hosted backups cover the entire workspace, including the private account profiles and ledger. The timer runs at 02:00 UTC. The service waits for active writers, encrypts directly to `age` for the operator's public recipient, and uploads ciphertext. The operator must configure independent expiry if the timer stops. Live deletions can persist in managed backups for up to 14 days. A restore goes into a new private directory. The runbook keeps the tunnel closed until subsequent deletions have been reconciled. [Backup and restore scripts](../../scripts/workspace_backup.py) · [Linux deployment and monthly drill](../deploy-cloudflare.md)

### Verification

| Coverage | Result |
| --- | --- |
| Two private accounts, consent, export and erasure (T4, T11) | A real Chrome instance used two disposable signed identities against the local HTTPS application. The second researcher consented, imported synthetic measurements through the observed-data path, ran Analyse, generated a draft, downloaded the ZIP and deleted the account. The ZIP contained that researcher’s lab data, results and manuscript. The first researcher’s clinical result was absent. Signed server tests also checked a fresh sign-in, deletion after interruption and an export at full quota. [Browser harness](../../tests/browser/clinical.py) · [Account tests](../../tests/test_account_controls.py) |
| Rows, AI and ethics (T1, T2, T3, T6, T7, T9, T10) | The combined browser journey captured 130 same-origin requests and 17 POST bodies. No clinical canaries or exact protected effects appeared in those bodies, AI traffic, logs or workspace files. Browser/native parity passed for the 200-record fixture. The 20,000-record browser analysis completed in 1.66 seconds. The lab journey intercepted every outbound transport and checked for lab canaries. Existing tests covered policy refusals, caps, egress rules, headers, suppression and the ethics gate. [Network capture, methods, paths and sizes only](milestone-6/network-6.3.json) · [Lab canary test](../../tests/test_lab_egress_journey.py) · [Clinical tests](../../tests/test_clinical_workflow.py) |
| Storage and recovery (T5, T8) | Real `age` encryption and fresh-directory restore reproduced every fixture file’s SHA-256 and its empty directory. Rotation kept 14 UTC dates. A changed ciphertext and an occupied destination were rejected. A failed backup preserved the previous good copy. Tests covered in-flight writes, workers that outlive requests, and S3 commands using a simulated bucket. [Round-trip and retention tests](../../tests/test_workspace_backup.py) · [Snapshot locking tests](../../tests/test_backup_activity.py) |
| Monitoring (T4, T11) | Anonymous `GET /healthz` returned only status and version and created no workspace. Tests exercised success, unrecognised routes, malformed requests, auth failures and a forced 500. HTTP logs omitted bodies, emails, tokens, filenames and project IDs. The ten-minute alert tripped only above its configured 5xx threshold. [Monitoring tests](../../tests/test_http_monitoring.py) · [Operator instructions](../monitoring.md) |

All **403 Python tests** and **127 JavaScript tests across 14 files** passed. All 27 pinned Pyodide assets verified. Chrome used a temporary workspace copy, locally signed Access assertions and a simulated external provider. The recovery drill used local ciphertext storage. Production Cloudflare sign-in, VM encryption, bucket expiry and alert delivery need verification on the chosen deployment.

### Owner actions before admitting real data

- [ ] Select and record the cloud provider and region for the VM, bucket and any replicas. Verify encryption for disks, swap, temporary files and snapshots. Rehearse cutover, then retire the Mac’s production tunnel route. [Deployment guide](../deploy-cloudflare.md)
- [ ] Confirm each participating hospital or ethics committee accepts browser-only processing and the protected aggregate package. Researchers remain responsible for approval or waiver for each observed study.
- [ ] Keep AI off until the owner obtains OpenAI Zero Data Retention for the intended project, or configures an approved regional Azure OpenAI deployment. Verify effective retention, processing region and endpoint eligibility. Set the provider dashboard’s monthly budget and alerts and verify EvoLab’s per-user and global caps. [Provider setup](../ai-provider.md)
- [ ] Create the private backup bucket and an `age` key. Keep the recovery identity off the VM. Verify independent 14-day expiry, replicas, snapshots and incomplete-upload cleanup. Test upload and restore on the actual bucket, compare checksums, record the drill and repeat monthly. Verify deletion reconciliation before returning any restored workspace to service.
- [ ] Add the named pilot emails to Cloudflare Access. Rehearse clinical practice, lab consent, isolation, export and deletion with two real test logins through the production tunnel. Verify anonymous access is limited to the health probe and test both uptime and error notifications.
- [ ] Have the owner and lawyer review the privacy notice and terms, publish contact details, and confirm the actual hosting location, AI and operator log retention and institutional requirements. Enable private lab imports only after these checks.

Browser extensions and an unlocked researcher device can read an open tab. Protected aggregates can still be sensitive in small studies. Authorised operators can access hosted lab data. Each institution must assess those residual risks. The production provider’s retention settings and the published legal terms remain owner responsibilities.
