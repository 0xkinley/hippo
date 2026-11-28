# Milestone 8 review

## Session 1 · Journey backbone

Both study types include Frame. A project designed before Frame shows its legacy status and can copy the saved design into an unlocked brief draft. The existing Design entry remains available while the Frame editor and locking workflow are pending.

Stage pages show their saved source, direct navigation and a Go-ahead action. The paper meter reads the saved sources and the manuscript builders. Design choices retain locked versions and previous drafts. After analysis of observed data, a planning change requires a reason, appears in the notebook and must be disclosed in Methods before the manuscript can be exported.

### Independent reviews

- **Integrity** found that the paper preview lost author credits, partial clinical reviews could leave revoked sample-size receipts active, malformed brief metadata could appear locked, and citation-like words in amendment reasons could block Write. The preview now carries paragraph attribution, published-rate receipts and brief fingerprints are checked, and Methods renders the reason as quoted researcher text. Completed evidence maps are snapshotted before subsequent evidence edits so the earlier version can still be reviewed.
- **Statistics** found that new lab and clinical design versions could inherit old forecast or published-rate assumptions, and that an unchanged legacy protocol could fail to lock against a new review. Rule-based validation now rechecks the source when the design is rebound. The Simulate preview uses the saved, labelled power calculation and the same builder as Write. The review found no changes to the existing statistical tests, small-sample handling, multiplicity, effect sizes or intervals.
- **Researcher UX** found that keeping an older design left it as the main outstanding step, reachable pages could be disabled in the stage strip, and the new clinical Analyse link could clear protected results held in the browser. The navigation now reflects the recorded decision and available stages. Clinical Write opens separately to keep the in-browser analysis available. Archived sources open read-only.
- **Tests** found gaps in coverage for conflicting requests, action retries, archived clinical analyses and the copied legacy fixture. Tests now verify stale-token rejection without writes, idempotent retries, the chart-review guard and saved analysis history. The browser layout checks include a real legacy fixture and the journey components.

### Verification

The live walkthrough used a private temporary copy of `.evolab` at port 8798 with AI disabled. It exercised the journey with synthetic lab and chart-review projects. The original workspace was used only as the source of the copy.

- 703 Python tests passed, including 11 focused journey and evidence-history tests. The 166 JavaScript tests and syntax checks for every changed JavaScript file also passed.
- Chrome passed 96 page, theme and viewport combinations. The copied-workspace walkthrough checked all lab stages and the existing clinical Design, Expected results and Analyse pages at 375 px in Paper and Dark and at desktop width. None of the 375 px pages scrolled horizontally. The mobile Go-ahead bar has its own space so it cannot cover other controls.
- The walkthrough used Go ahead from Ask to Know and from Know to Frame, then returned to the evidence. It opened a cited paper preview and an earlier evidence map, created an unlocked legacy brief draft, and exercised Keep, Update and Restart. The original lock and earlier draft were still in the saved history after Restart.

Older evidence maps can be reopened when their exact saved inputs still verify. A historical receipt whose map changed before the archive was introduced remains in the history with an explicit unavailable message. Simulations without a supported power estimate or an observed comparison show why there is no manuscript text to preview.

## Session 2 · Shortlist, gap checks and compare

Frame now opens from Know into a shortlist of evidence-backed opportunities. Researchers can pin up to five, swap or park an idea with its notes, and add a research idea with optional question fields. An explicit request for Hippo suggestions can add up to three attributed pins checked against the saved map. Searches that change can leave a pin on the list with a clear status about its older evidence.

Gap checks run in the background. The results show a verdict, individual FINER ratings, certainty and quick feasibility. The public-health lens adds an equity question. Researchers can save their own judgement beside the original rating, compare up to five ideas, request a challenge, and choose an idea for a future brief. A choice made after analysis of observed data requires a reason and leaves an audit record.

### Independent reviews

- **Integrity** found that Methods alone could be mistaken for a reported answer, partial search previews could be mistaken for no hits, and a citation for one rating could lend unsupported claims to another. A verdict now distinguishes a Methods match from an outcome reported by the same paper, and an empty-search verdict requires verified search totals and a registry response without missing records or pages. Each proposed appraisal and issue is checked against its own receipts. Structured researcher ideas also check matching saved publications and full-text locations. The shortlist agent uses the shared receipts schema.
- **Statistics** found that indirect evidence, truncated receipt lists and a number quoted with a different unit could overstate certainty. Certainty now reflects the designs and applicability of the inspected sources and remains unknown when those inputs cannot establish it. AI-authored appraisal reasons are qualitative, and the public-health lens asks about population data and access. The comparison identifies top risks by severity and presents each criterion independently. Existing analysis methods, sample-size calculations and interval formulas stay in their original tools.
- **Researcher UX** found that same-outcome comparisons were hard to distinguish in Check, Compare and Swap, and a completed background job could discard an unfinished note or judgement. These views now identify the exposure, comparator and timing. A refresh preserves open disclosures, typed values, focus and text selection.
- **Tests** identified gaps in HTTP-level replay, interrupted-job recovery, and preserving an earlier brief draft. Regression tests now exercise real route permissions with injected provider and search responses, recover an orphaned job while retaining its saved check, and verify that selecting a different opportunity preserves a draft and locked Design.

### Verification

The walkthrough uses synthetic projects on a private temporary copy of `.evolab` at port 8798. The model and literature responses are injected test fixtures, and external outbound calls are blocked. A supported gap describes the exact and broader searches Hippo completed. It leaves wider coverage and unreported outcomes open for checking.

- The full suites passed with 730 Python tests and 171 JavaScript tests. All changed JavaScript files passed syntax checks. The 27 focused Frame tests include outage and malformed-response handling, invented citations, and changes to an evidence input while a job was running.
- Chrome passed all 96 layout combinations. The copied walkthrough passed at desktop width and at 375 px in Paper and Dark. It followed Know into Frame, opened AI suggestions with receipts, swapped a sixth idea, parked items, completed gap checks and a challenge, saved a researcher rating and chose an idea. The page fit the viewport while the comparison board swiped within its own area.
- Copied-workspace verification also caught internal fingerprints being treated as protected text by the gateway. Opportunity IDs and fingerprints now stay with the local job record. A regression checks a fingerprint containing a long sequence of digits.

The selected idea is available for Session 3. Brief drafting, locking and the brief-to-Design handoff remain in that session.

## Session 3 · Study briefs and the Design handoff

Frame uses a bounded Brief writer to propose two or three distinct alternatives from the chosen comparison. The editor supports individual field edits, combining fields, discarding alternatives, and an editable form when generation fails. Initial generation and two regenerations per gap are available each UTC day. The researcher locks a version after defining the primary outcome, setting or deferring the meaningful difference, confirming the route, and completing any replication reason or high-priority risk acknowledgement.

The lab and chart Design paths pin the exact locked brief fingerprint. Design shows the source and prefilled fields, and flags overlap when verified published evidence supports a matching comparison. Reopening or parking a brief keeps the old Design and shows the next step. The paper meter previews the rationale, objective and hypothesis using the same builder as Write. Changes made after analysis of observed data require a reason, which appears in the notebook and Methods.

### Independent reviews

- **Integrity** found that the same number in an unrelated receipt could support an invented hypothesis, copied fields could lose AI attribution, and malformed metadata or a concurrent evidence change could invalidate a lock. AI hypotheses are qualitative, prior evidence uses saved passages, and numeric feasibility is checked against the relevant calculation fields. Combined fields retain author credit. Signed versions and current evidence are checked under the active evidence lock. The post-data guard requires a new reason when a draft's saved reason predates observed analysis.
- **Statistics** found that the broad study period could override the primary measurement time, duplicate outcomes and identical groups could block Design after locking, and a published effect could be used for an enrolment reduction outside the researcher's meaningful-difference target. Design now uses the primary assessment time and shows the broader period separately. The checklist rejects duplicates and identical comparisons. Power planning displays the target with its units and keeps the expected effect and variability as separate inputs. The existing estimators, small-sample methods, intervals and multiplicity procedures are shared with earlier designs.
- **Researcher UX** found that selecting a gap left the next action below the appraisal cards, saved citations were hard to edit, and an earlier Design could look like it used a newer brief. Choosing a gap now opens its brief. Phone users swipe the alternatives within their panel. The editor offers exact saved passages and preserves focus during polling. Design distinguishes the brief actually used from the newly available one, provides an explicit recovery for an unlocked chart draft, and links to Frame when relocking is required.
- **Tests** identified missing coverage for a revised brief after Design was locked, invalid provider outputs, and the editor's request size. Offline regressions cover update and restart from the new brief, preservation of the prior signed Design, malformed JSON and unknown source aliases, outdated worker results, and the daily request cap. The body limit allows bounded UTF-8 drafts with multiple verified passages. Separate regressions cover prior-study overlap and previous clients using `plan_id`.

### Verification

The full suites passed with 753 Python tests and 177 Node tests. Every changed JavaScript file passed syntax checking. Chrome passed 96 layout combinations. The walkthrough used synthetic fixtures injected into the server on a private temporary copy of `.evolab` at port 8798, with external outbound calls blocked.

- The walkthrough passed at 1280 px in Paper and 375 px in Paper and Dark. It followed Ask and Know into Frame, generated and edited a brief, checked that the meaningful difference blocked locking until explicitly deferred, opened the locked brief's paper preview, and checked the source and prefilled outcome in Design. Changing the gap returned to the shortlist and preserved the signed brief. Both mobile layouts fit the viewport and kept swiping within the alternatives panel.
- The isolated session patch also passed 752 Python tests and 172 Node tests against the committed base. The working-tree totals include pre-existing tests outside this commit.

The separate tabular planner receives the research question for public-data and researcher-data routes. Lab and chart Design carry signed brief fingerprints through their versioned workflows. Public dataset suggestions link to candidates already present in Know's OpenML catalog results and identify the population and variable fit as items for the researcher to check.
