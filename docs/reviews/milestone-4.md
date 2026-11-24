# Milestone 4 review

## What shipped

- **Write** opens a draft from a saved analysis in the current locked design. The order is Figures, Results, Methods, Introduction, Discussion, Abstract and References. Each section keeps sources, paragraph authorship, edit history and explicit acceptance. Methods reuses housing and assay details and attaches the ARRIVE checklist. The draft supports Vancouver and APA references, local wording assistance and an AI-use disclosure.
- Word embeds observed figures with their legends. Markdown and the local bundle carry the same manuscript, with figure files included in the bundle. The accepted observed manuscript can be exported with human-author citation metadata or sent to a private Zenodo draft after explicit confirmation in the local workspace.
- The project page leads with one next action. The guided tour uses a generated, labelled synthetic project. Browser AI actions report background progress. A footer links to privacy controls and lets a tester save feedback locally.
- The hosted pilot validates Cloudflare Access JWTs against the configured issuer, audience and signing keys. It gives each account its own workspace and applies request limits, storage quotas and deletion checks. The pilot is limited to synthetic practice and public sources. [Cloudflare deployment guide](../deploy-cloudflare.md)

## Reviews and fixes

| Review | Findings and fixes |
| --- | --- |
| Integrity | Copied sources and analysis are pinned to their saved digests. Local wording edits preserve the meaning of cited claims and the direction of comparisons. A practice draft carries a synthetic label and withholds numerical Results, measurement figures and publication actions. Zenodo uses only an explicit local handoff of the reviewed aggregate files. |
| Statistics | The first pass missed tests that report only an adjusted p-value. The template now includes those values, saved effect sizes and intervals, and zero-count groups. The checker rejects untraceable numbers attached to units, unrelated values used as p-values and AI edits that alter numeric operators. Discussion gives priority to comparably timed, matched groups and withholds direction when an outcome has measurement issues. |
| Researcher experience | The cardio workflow was checked at desktop and 375 px in Paper and Dark. The editor guides the researcher from Results to the next section and keeps overlap notes, sources, history and AI controls in disclosures. The Word render prompted a shorter Abstract and more spacing between paragraphs. |
| Tests and hosting | Signed HTTP fixtures check cross-account access to project, Write and background results, plus request quotas and deletion. Project deletion also removes its cached background responses. The storage cap covers temporary tabular work files. Export tests cover image embedding, publication eligibility, anonymous practice results and the explicit private-draft gate. |

## Live verification

Chrome used a copy of the previous cardio practice project. It created the seven-section draft from the saved synthetic analysis, opened the Results placeholder, saved and accepted Methods, edited the Introduction outline and checked paragraph authorship. Word, Markdown and ZIP downloaded successfully. The phone layout had no horizontal overflow in either theme.

The copied project had synthetic measurements. The observed-results path, exact statistics, checked citations, embedded figures and ARRIVE output were exercised using isolated test fixtures. Both practice and observed-fixture DOCX files rendered in LibreOffice. Zenodo requests used a test adapter.

Cloudflare verification used signed Access fixtures, local tunnel ingress validation and a launchd configuration check. The public tunnel and email sign-in depend on the pilot operator's Cloudflare account and hostname.

The isolated commit candidate passed **273 Python tests and 103 JavaScript tests**. The Python socket audit recorded zero network attempts, and the edited JavaScript files passed syntax checks.

[Desktop Write stage](milestone-4/write-desktop-paper.jpg) · [Paper phone view](milestone-4/write-phone-light.jpg) · [Dark phone view](milestone-4/write-phone-dark.jpg)
