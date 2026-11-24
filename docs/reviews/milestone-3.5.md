# Milestone 3.5 review

## What shipped

- A locked lab design can start a local Evo job from **Get my experiment ready**. The project feed shows progress, tool results and downloadable outputs. Stop keeps completed work, and Resume or Retry runs unfinished or failed steps. Each completed, failed or interrupted attempt records its result in the project notebook.
- The run kit includes blinded animal slots and an investigator-only allocation key, a dated assessment calendar, a body-weight dose workbook, CSV and Excel data-entry templates, a materials checklist, and Word and PDF protocol drafts. The ethics step shows a preview and requires explicit release for local download. Committee approval stays pending.
- Stats checker, Ethics checker and Virtual mouse run in parallel and report separate verdicts. Virtual ranges use the existing evidence engine and include the simulated label, source information and uncertainty caveats.
- Analyse recognizes correctly named kit files with the saved locked schema and blinded assignments. It displays the uploaded results beside the separate dry run when available. The clinical retrospective feed registers six Milestone 5 placeholders.

## Review findings and fixes

| Review | Findings and fixes |
| --- | --- |
| Integrity | The saved seed could reveal allocation. It now stays in private run state and the investigator-only allocation key. Pre-confirmation upload warnings preserve blinded codes. Raw weights, measurement values and unspecified doses stay blank. Local ethics release and successful artifact writes are checked before download. |
| Statistics | A loosely matched allocation instruction could be mistaken for simple randomisation. The generator now accepts known, explicitly supported procedures. Replication designs flag the distinction between independent-group power and blocked analysis. Forecast receipts show contributing publications and uncertainty warnings. Analyse checks the recorded sex when a forecast specifies it and labels retrospective or undated comparisons. |
| Researcher experience | A failed calendar step needed a direct way to supply the missing date. Retry now has an inline date field. The ethics draft can be read before release. Progress updates preserve the feed's open rows and focus, and file guidance explains which template fields to preserve. |
| Tests | Added stop and resume, parallel execution, partial-write recovery, stale-lock and draft-release coverage. Version checks for run mutations now take the project lock. The intake tests cover mixed kits, changed headers and assignments, and keep simulated ranges outside stored measured results. |

## Live verification

Chrome ran against a copy of the workspace with the synthetic four-group cardio project. The feed showed the running job and its Stop control. The calendar step reported the missing start date, then succeeded after a date was entered on retry. Chrome opened the ethics preview before release, then downloaded examples of all six file types. The project feed fit without horizontal scrolling at 375 px in Paper and Dark.

Analyse recognized the three filled kit templates and their assay types automatically. It accepted 192 synthetic measurements and reopened the nine group comparisons after the page was reloaded. The live copy did not have matching publication data for numeric ranges, so the forecast column explained why each comparison was unsupported. The focused interval test verified a numeric case from two isolated source fixtures. The clinical project showed all six planned steps.

The isolated commit candidate passed **245 Python tests and 91 JavaScript tests**. Its Python socket audit recorded zero network attempts. All edited JavaScript files passed syntax checks.

[Desktop activity feed](milestone-3.5/activity-desktop-paper.jpg) · [Paper phone view](milestone-3.5/activity-phone-light.jpg) · [Dark phone view](milestone-3.5/activity-phone-dark.jpg) · [Analyse comparison](milestone-3.5/analysis-run-kit-paper.jpg)

## Limits

- Allocation and dosing worksheets require a supported individual-animal allocation procedure and a locked sample size. Other designs can still export blank data-entry templates. The dose worksheet uses the locked per-administration dose and leaves the weight blank for entry.
- Calendar exports include visits and procedures with dates that can be resolved from the selected start date and locked wording. Ambiguous dates stay in the schedule for review.
- Forecast intervals require comparable publication evidence. A dry run can report that no range is supported. The kit comparison is descriptive and does not update calibration.
