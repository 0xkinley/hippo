# Milestone 2.5 review

## What shipped

- **A. Housekeeping.** Replayed the bundled doxorubicin EF evaluation and committed the existing benchmark and playback work on its own. Removed the two ignored Codex backup folders. Ask builds PubMed queries from study concepts and shows the exact terms before searching.
- **C. Study type.** The registry supplies stage wording, vocabulary, design templates, reporting checklists, analysis choices, reviewer rules, simulation availability and sensitivity defaults. Lab and retrospective projects start from separate cards. Existing projects resolve to the lab type and save that type on their next project edit.
- **D. Evo.** Each project receives a single state-based suggestion. Opening the suggested step requires approval. Evo uses the locked-design checks and predictor shared with the virtual lab. The notebook records approved actions and stamped what-if responses.
- **E. Simulate.** One simulator starts from the locked outcome, group, dose and visit. It distinguishes a forecast, a published observation and a setting that needs more evidence. Nearby settings are actionable. The illustrated mouse highlights the heart for cardiac outcomes and respects reduced motion.
- **F. Know.** A cited finding leads the page. The shortlist shows up to five evidence-grounded leads. Alternate visit labels from the same paper stay in the matrix. Nerd mode reveals technical details.
- **G. Research journey.** Home has a deduplicated shelf, a collapsed archive and a source Library. Projects have a horizontal six-stage map, findings in plain language, and a consistent visual treatment in Paper and Dark. Ask can start a new search version inside the same project. Design starts from a Know comparison and makes near-replication and planned animal use visible.

## The 16 P1 audit items

| Area | Resolution in the cardio flow |
| --- | --- |
| Navigation and Home | My projects, Library and Methods guide lead the experience. Legacy scientist and memory views sit in the archive's Nerd mode. The two saved copies of the same question yield one active folder. The older record stays accessible in the archive. |
| Project | The measured finding replaces job logs in the overview. The locked design lists its outcome, visit and group count. Analyse and Write say Coming soon. |
| Ask | The older fields receive an editable suggestion that separates both exposures. The locked primary outcome is offered as a choice. A rerun shows the exact query and preserves the prior screening and evidence under its original search version. |
| Know | Four records met screening criteria and three eligible publications supplied usable extractions. The apparent top gaps came from alternate visit labels, so the shortlist offers to widen the search. The cited day-27 finding, comparator and scope are visible. |
| Design | The comparison card replaces the gap dropdown. Daniel et al.'s day-27 comparisons are linked beside the planned day-28 visit. The stored power estimate is 184 mice, 46 per group across four groups. The 8-per-group comparison is explicitly unpowered. |
| Simulate | The combined group opens at the locked day 28 and 24 mg/kg. The page explains the evidence limit and offers day 27. One published study measured −12.9 EF percentage points for the combined exposure and −5.6 for the drug alone, each relative to saline. One integrated panel holds settings, evidence, playback and access to saved runs. |

## Sub-agent reviews

| Review | Finding and resolution |
| --- | --- |
| Integrity | The dose-response figure attempted to animate an illustration that its markup had omitted. It now uses the shared illustration and a visible simulation stamp. The benchmark scope and held-out identifier live with the bundled data. Know and Project display attribution beside promoted findings. Concurrent search changes now block obsolete simulation writes and each new run records its review ID. |
| Statistics | Reproduced mean absolute errors of 12.9 EF percentage points for the fitted model and 16.5 for assuming zero effect. The check covers two visits in one held-out publication. Preview receipts now include study-count, animal-match and interaction limitations. Additive intervals are labelled conditional. The shared-control check validates the study, cohort, animal attributes, units and control statistics. The dose-response view identifies unmeasured schedule settings and explains its sensitivity band. |
| Researcher experience | Assessed all five pages across both widths and themes. Shortened the mobile findings, positioned day and exposure scope next to the comparator, removed the Home decoration that crossed text, and prioritised stage actions over Evo links. The reviewer checked the refreshed phone screenshots and found the Project action visible without scrolling. |
| Tests | Reproduced and fixed a race that could save an obsolete simulation and a preview issue that left options visible after editing settings or a failed request. New tests cover concurrent replacement, saved-run provenance and stale preview recovery. The full Python suite recorded zero socket or DNS attempts under an audit hook. |

## Verification

The browser run used an isolated copy of .evolab with the cardio project and public review plans carried forward from the Milestone 2 verification copy. It checked the one-folder shelf and archive, Library, persistent theme switch, six-stage map, Evo approval and notebook, day-27 action, independent benchmark drilldown, Know Nerd mode, locked Design and retrospective onboarding.

The day-27 action displayed published observations and kept the previous saved run available. One publication supplies those two contrasts against a shared saline group, which falls short of the independent evidence required for a forecast. The benchmark's frozen artifacts reproduce its scores. The timing of the original blinding relies on the recorded benchmark account.

All **163 Python tests** and **70 JavaScript tests** passed. Every UI JavaScript file passed a syntax check. Search revision and retry tests used injected retrieval and model responses. The browser reviewed the exact query before approval and used saved public evidence. Retrospective protocol building and the later lifecycle stages remain planned for their respective milestones.

## Screenshots

Captured at 1440 × 1000 on desktop and 375 × 812 on phone. All five pages fit the 375 px viewport in both themes. Captures used reduced motion for repeatability.

| Page | Desktop dark | Desktop Paper | 375 px dark | 375 px Paper |
| --- | --- | --- | --- | --- |
| Home | [Before](milestone-2.5/before/home-desktop-dark.jpg) · [After](milestone-2.5/after/home-desktop-dark.jpg) | [Before](milestone-2.5/before/home-desktop-light.jpg) · [After](milestone-2.5/after/home-desktop-light.jpg) | [Before](milestone-2.5/before/home-phone-dark.jpg) · [After](milestone-2.5/after/home-phone-dark.jpg) | [Before](milestone-2.5/before/home-phone-light.jpg) · [After](milestone-2.5/after/home-phone-light.jpg) |
| Project | [Before](milestone-2.5/before/project-desktop-dark.jpg) · [After](milestone-2.5/after/project-desktop-dark.jpg) | [Before](milestone-2.5/before/project-desktop-light.jpg) · [After](milestone-2.5/after/project-desktop-light.jpg) | [Before](milestone-2.5/before/project-phone-dark.jpg) · [After](milestone-2.5/after/project-phone-dark.jpg) | [Before](milestone-2.5/before/project-phone-light.jpg) · [After](milestone-2.5/after/project-phone-light.jpg) |
| Know | [Before](milestone-2.5/before/know-desktop-dark.jpg) · [After](milestone-2.5/after/know-desktop-dark.jpg) | [Before](milestone-2.5/before/know-desktop-light.jpg) · [After](milestone-2.5/after/know-desktop-light.jpg) | [Before](milestone-2.5/before/know-phone-dark.jpg) · [After](milestone-2.5/after/know-phone-dark.jpg) | [Before](milestone-2.5/before/know-phone-light.jpg) · [After](milestone-2.5/after/know-phone-light.jpg) |
| Design | [Before](milestone-2.5/before/design-desktop-dark.jpg) · [After](milestone-2.5/after/design-desktop-dark.jpg) | [Before](milestone-2.5/before/design-desktop-light.jpg) · [After](milestone-2.5/after/design-desktop-light.jpg) | [Before](milestone-2.5/before/design-phone-dark.jpg) · [After](milestone-2.5/after/design-phone-dark.jpg) | [Before](milestone-2.5/before/design-phone-light.jpg) · [After](milestone-2.5/after/design-phone-light.jpg) |
| Simulate | [Before](milestone-2.5/before/simulate-desktop-dark.jpg) · [After](milestone-2.5/after/simulate-desktop-dark.jpg) | [Before](milestone-2.5/before/simulate-desktop-light.jpg) · [After](milestone-2.5/after/simulate-desktop-light.jpg) | [Before](milestone-2.5/before/simulate-phone-dark.jpg) · [After](milestone-2.5/after/simulate-phone-dark.jpg) | [Before](milestone-2.5/before/simulate-phone-light.jpg) · [After](milestone-2.5/after/simulate-phone-light.jpg) |
