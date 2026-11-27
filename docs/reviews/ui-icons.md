# hippo UI, icons and typography

The audit used an isolated copy of the dashboard and two synthetic projects. The clinical project has an editable protocol and a saved Search strategist run. The lab project has a locked design, a saved analysis and a manuscript. Both screenshots in each pair use the same fixture, theme and viewport. The baseline is commit `bc9518d`.

## Project stages

At 375 px, “Expected results” ran into “Analyse”. The mobile map now uses three columns across two rows. Labels wrap within their own column. At desktop widths, the six stages stay in one row.

| Viewport | Before | After |
| --- | --- | --- |
| 375 px · Dark | ![375 px Dark project before, with adjacent stage names touching](ui-icons/before-stages-375.png) | ![375 px Dark project after, with separated stage labels](ui-icons/after-stages-375.png) |
| 1280 px · Paper | ![1280 px Paper project with the original stage symbols](ui-icons/before-stages-1280.png) | ![1280 px Paper project with Lucide stage icons](ui-icons/after-stages-1280.png) |

## Agent steps and receipts

The expanded step list previously printed part of the specialist's JSON response and labelled the receipt “call subagent”. Each step now describes its result and names the evidence available from the receipt. The receipt drawer keeps the original structured result under **Nerd mode**.

| Viewport | Before | After |
| --- | --- | --- |
| 375 px · Dark | ![375 px agent steps showing the stored response](ui-icons/before-steps-375.png) | ![375 px agent steps with a readable result and receipt](ui-icons/after-steps-375.png) |
| 1280 px · Paper | ![1280 px agent activity showing the call subagent receipt](ui-icons/before-steps-1280.png) | ![1280 px agent activity showing the specialist's result](ui-icons/after-steps-1280.png) |

## Fonts and icons

Bricolage Grotesque sets headings, stage titles and large card figures. Figtree sets body text and controls. DM Mono sets statistics, intervals, identifiers and code. The eight type sizes run from 12 to 48 px. Text uses a 1.5 line height and headings use 1.1. Result lines and statistics tables use tabular figures. The journal figure renderer and the manuscript templates keep their publication fonts.

The four local WOFF2 files total 160,924 bytes. The two preloads contain the variable display and text faces. Each font uses swap and a locally adjusted fallback. The build pins the upstream Google Fonts OFL release files at revision `5026800714d07231937d92eb4cceabf06e05d74e`, verifies the source hashes and records the subset and licence hashes. Bricolage retains its optical-size and weight axes. The subsets include Latin and Latin Extended characters and scientific symbols such as −, ×, ±, ·, ≥, ≤, µ and °. [Font manifest](../../evolab/ui/fonts/manifest.json) · [Rebuild script](../../scripts/build_ui_fonts.py)

Lucide 0.468.0 supplies the 40 symbols referenced by the UI. The local component sets the accessible presentation, image size and stroke. The pink product mark is shared by the header and favicon. The Hippo mascot keeps its original artwork. [Lucide manifest](../../evolab/ui/vendor/lucide/manifest.json) · [Licence](../../evolab/ui/vendor/lucide/LICENSE)

## Researcher and owner views

Researchers see an agent’s status and can inspect its actions and receipts. The project activity drawer shows time, purpose, data classes and request size. Private billing fields are omitted from the researcher API responses and downloads, including older generated activity records. Study funding estimates remain available in Design. The signed owner view lists each agent run’s own spend and token counts, daily and monthly totals and remaining funds. Unavailable historical token counts are marked unavailable. [Reporting implementation](../../evolab/owner_metering.py) · [Signed route tests](../../tests/test_evo_agents.py)

Background work waits for capacity at the minute, UTC day or UTC month boundary. Researchers can stop a queued agent or Know job. A worker rechecks data policy and capacity before sending the queued request. An individual request that cannot fit in a full window ends with a plain-language status. [Operating details](../ai-provider.md#usage-in-hippo)

## Verification

The Playwright suite visits Home, Project, Ask, Know, Design, Simulate, Expected results, Analyse, Write, Library, Methods guide, Where your data goes, account controls, the privacy notice and pilot terms. Each route runs at 375, 768 and 1280 CSS pixels in Paper and Dark. Across 90 page, theme and width combinations, it checks computed font families, verifies representative painted glyphs with Chromium, measures rendered geometry, opens the project notebook, steps and a receipt, and checks a methods disclosure. A long unbroken title exercises wrapping at 375 px. Deliberately broken controls and font substitutions exercise the guard itself. [Browser suite](../../tests/browser/layout.cjs) · [Geometry checks](../../tests/browser/layout-geometry.cjs)

The baseline measured the Design selects at 50 and 68 px on the two wider viewports. The form now uses a consistent 44 px select height. Below 768 px, controls and link chips have a minimum 44 × 44 px target. The associated label provides the target for a small native checkbox or radio. [Test setup](../../README.md#hosted-pilot)

The extended browser fixture also checks fonts and public wording in 68 additional rendered states, including five archived study types, onboarding, intake, examples, Library, error screens and the tour. The nine agent journeys exercise real nested receipts with their details open. The signed clinical journey exercises the browser worker and compares its calculations with Python. [Extended route checks](../../tests/browser/public-routes.cjs) · [Agent journeys](../../tests/browser/agent_feed.py) · [Clinical parity](../../tests/browser/clinical.py)

Fixture downloads are opened recursively to check filenames, text and metadata in ZIP, Word, Excel, PDF, calendar and figure files. Exported replay packages are checked against their hashes and held-out predictions. Researcher-authored scientific wording is preserved, including deliberate journal disclosures. [Export checks](../../tests/ai_identity_scan.py)

The final regression run passed 619 Python tests, 157 JavaScript tests and all 62 recorded agent evaluations. The backup suite encrypted and restored its fixture workspace with age installed.
