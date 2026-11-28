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
