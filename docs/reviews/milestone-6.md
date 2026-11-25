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
