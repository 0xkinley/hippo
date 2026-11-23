# Milestone 1 review

## Live verification

The browser run used a temporary copy of the existing EvoLab workspace and the question “Does chronic stress worsen doxorubicin-induced cardiotoxicity in mice?” OpenAI proposed the structured fields. The operator removed a redundant population entry and confirmed an edited PubMed query that included common synonyms for psychosocial stress. The query, source-specific searches, decisions, model attribution, input records and extractions are saved with the project. The recorded OpenAI model was `gpt-4.1-mini-2025-04-14`.

The search, progress display, stop, resume and restart recovery were exercised from the dashboard. PubMed returned four records. Three mouse papers were included and their abstracts extracted. The rat-only paper was excluded. Two included records were versions of the same paper. The published version contributes to the matrix, and both citations remain inspectable. A populated cell for Nppa expression opened its published source. [Published paper](https://pubmed.ncbi.nlm.nih.gov/42977987/) · [Linked preprint](https://pubmed.ncbi.nlm.nih.gov/41542045/) · [Second mouse study](https://pubmed.ncbi.nlm.nih.gov/35942624/) · [Excluded rat study](https://pubmed.ncbi.nlm.nih.gov/9813491/)

The saved map had eight comparison rows and fifteen endpoint columns. No independent pair met the map's matching rules for an established or opposing direction. The trial search found no posted result for its terms. GEO returned two mouse dataset records with platform and sample counts. The local OpenML catalog returned no match. These are outcomes of this search. [GSE313130](https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE313130) · [GSE313129](https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE313129)

## Integrity review

- The first run included a rat-only paper. Screening now checks the confirmed species using a source passage and marks unsupported inclusions for exclusion or full-text review. Decisions carry a screening rule version and producer. Resuming rechecks stale decisions.
- The first run exposed numbers and passages the model had reworded. Extraction now selects numbered source passages. EvoLab resolves the identifiers to the original text, validates quantities, and retries a validation failure once. A failed row stays visibly incomplete. Corrections retain the original extraction and provenance.
- The gap map omits superseded preprint votes, retractions and records marked as duplicates. A compound endpoint can describe variables that move in opposite directions. It has an unclear direction in the map until a researcher checks the individual measurements.
- Saved extractions are matched to current record digests. The standalone review routes cannot change an active research project's saved search or replace its screening with the legacy workflow. Researcher notes cannot mark Ask or Know complete without their underlying work.
- Only clicked actions send search terms, the question or public paper text. The OpenAI request uses strict structured output and records the returned model. Credentials stay in the backend. Public source redirects are host-restricted. No dataset files are transmitted by Ask or Know.

## Statistics review

- Matrix cells count distinct publications within species, intervention, comparator, endpoint and time point. Cell experiments additionally require a named cell system for directional comparisons. Opposing directions must come from distinct eligible publications. Missing, mixed or null directions do not establish equivalence.
- GEO sample counts and trial listings describe discovery records. They are excluded from cross-species direction comparisons. No inferential tests are run in this milestone.
- Reviewer 2 flags a small corpus, a single represented species, shared affiliation where known, missing/low-confidence extraction and linked or compromised publications. Last-author affiliation is only a proxy for laboratory identity. Cohorts can overlap without being flagged in PubMed, and different terms for the same outcome can split a matrix column.

## Researcher experience review

- The shelf retains the earlier studies alongside the project folders. Each stage has an explanation, status, and output. Researcher confirmation precedes search. The four later stages are visible as future milestones.
- The screening view supports reversible researcher inclusion for an individual paper. In the follow-up live run, Bian's rat paper was included as a researcher exception and its extraction retained rat as the species. All four extractions were validated. The record displays the original mouse-eligibility assessment, its model attribution and the undo control. A source failure is distinct from a search with zero matches.
- The revised evidence map brings the shortlist and full matrix into one section. On the completed workspace copy, 16 cells contained a reported finding. Of the 104 empty cells, 4 were marked **Explore first**, 30 **Check first**, and 70 **Defer for now**. All four leading comparisons referred to different time labels extracted from the same publication. Opening one showed both labels, the paper and a three-step reading plan. Saving a checkmark, reloading the view, filtering to started plans and clearing the checkmark all worked in the browser.
- At 375 CSS pixels in dark mode, the page, document and viewport each measured 375 pixels wide. The matrix scrolls inside its own region.
- The live run exposed an unrelated OpenML dataset suggested only because the question and dataset both used a duration adjective. Catalog matching now requires more than “chronic” or “acute” alone.

## Test review

- In-memory HTTP requests exercise project creation, list/detail, field and query validation, status changes, confirmed terms, piece identifiers, origin checks, independent review plans and the guard on legacy mutations.
- Offline worker tests send realistic Responses payloads through the provider boundary. They exercise unavailable and malformed model output, source failures, GEO metadata, stop/resume, duplicate starts, server restarts, provenance checks and invalid evidence.
- Deterministic evidence fixtures cover corrections, distinct publications, retractions, linked versions, opposing and ambiguous directions, context-specific gaps and human comparisons. Fixtures live in the test suite.
- All 98 tests passed, including a run with DNS and socket connections blocked. All three changed JavaScript files passed Node syntax checks. The browser verified the completed map, the model label, the posted-result search, GEO records, the screening audit a live citation drill-down and attributed OpenAI wording for one of the computed gaps.

![Completed Know run at phone width](milestone-1-phone.jpg)
