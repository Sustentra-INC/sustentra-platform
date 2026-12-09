# Demo-only features

Everything the app does differently in the demo (`NEXT_PUBLIC_S1_DATA_MODE=fixture`, demo.sustentra.com)
from staging and production (`backend`). A feature in part A has never worked on real data: if it is
missing on staging, it was not lost there.

Checked on staging `fc5f4915`, 6 Dec 2026. Line numbers are from that commit.

## How the list was made (re-run it)

From `frontend/`, excluding `node_modules`, `.next`, `features/s1/tests` and `features/s1/demo-backend`:

```bash
grep -rnE --include="*.ts" --include="*.tsx" 'dataMode (===|!==) "(fixture|backend)"' app features lib middleware.ts
grep -rnE --include="*.ts" --include="*.tsx" 'NEXT_PUBLIC_S1_DATA_MODE' app features lib middleware.ts
grep -rnE --include="*.ts" --include="*.tsx" 'STAGING_SCREENS|isDemo|demoMode|DEMO_MODE|isFixture|fixtureMode|useDemo|"fixture"' app features lib middleware.ts
```

Results on `fc5f4915`:
- `dataMode` comparisons: 117, all in `features/s1/pages/S1WorkpaperApp.tsx`. `dataMode` is set once, at `S1WorkpaperApp.tsx:237`.
- `NEXT_PUBLIC_S1_DATA_MODE` read directly: 8 places in 6 other files, plus the one at `S1WorkpaperApp.tsx:237`.
- `STAGING_SCREENS`: set at `S1WorkpaperApp.tsx:240` to `dataMode === "backend" || dataMode === "fixture"`, so it is always true. It gates nothing.
- The other terms: no matches.

## A. Features only in the demo

| Where | What the user sees in the demo | Live today | Needs for real data |
|---|---|---|---|
| (removed) the `allowAddValue` gate | The highlighter and "+ Add a value" in Extraction review | Offered on uploaded pages and typed; in the demo they keep the session only | Live on `fe-backup/b-live-wiring` (B-1): saves through `POST /documents/{id}/added-values`; the demo still keeps the value in the session (`ExtractionReview` without `onPersistAdd`). |
| `S1WorkpaperApp.tsx:2506-2507` (`drawnWhole`) and `:2516-2519` (`DemoDocument`) | The demo's bills drawn whole, every value highlighted in the text | The real page image, with boxes only where the reader recorded a position | Stays demo-only (report section 1). |
| `S1WorkpaperApp.tsx:2017-2035` (`assistantData`), `S1Chrome.tsx:212-214` | Ask Sustentra answers from the engagement's figures and offers actions such as drafting a request | Signed in (`live={Boolean(user)}`), it answers from fixed help text (`LIVE_KB`, `AssistantWidget.tsx:159-226`) | Backend B-8 (not live). Report section 4.8 names a frontend-only option that touches coverage; ask Thanishque first. |
| `app/api/assistant/route.ts:49` | The demo assistant's server route | Answers 404 | Same as the row above (B-8). |
| `api/requestThreads.ts:108` | A request reply file's preview comes from the demo backend, which has its own copy of every file. A CSV table in the browser was in the demo until S-07 (`4c6669a4`, per audit 6 Dec, not re-checked) | The server preview: PDF, PNG and JPEG only; 415 for anything else | Backend B-5 for CSV, Excel, Word and email files (not live). |
| `S1WorkpaperApp.tsx:2577-2581` (`onUploadSample`, `sampleFilename`) | "Upload sample" in the Upload dialog, with its walkthrough | Not offered | Nothing: a demo walkthrough. |
| `S1WorkpaperApp.tsx:2129` (`onReset`) | Reset in More actions, which puts the demo back to its start | Not offered | Nothing: a demo control. |
| `S1WorkpaperApp.tsx:246`, `:2064-2072` (`DemoSignIn`) | The demo sign-in page, with a "Keep me signed in" box (`DemoSignIn.tsx:69-72`) that does nothing | The real sign-in (`middleware.ts:36`, `app/page.tsx:22-27`) | Report section 3 says to remove the box. It is on the demo's sign-in only, not on staging's. |
| `S1WorkpaperApp.tsx:245`, `:567-580` | The demo keeps its state in the browser, so a refresh keeps it | The server keeps it | Nothing: demo storage. |
| `BackendOutputScreen.tsx:121-124` | "Download workpaper" serves a fixed file (`/demo/cascade-provisions-2025-workpaper.xlsx`) | Built by the server (`/engagements/{id}/export`) | Nothing. |

## B. Features only on real data (the demo doesn't show them)

Listed so they aren't taken for demo features that "never worked".

| Where | What the user sees live |
|---|---|
| `BackendOutputScreen.tsx:126` | The list of saved workpaper copies on Findings and conclusions. |
| `S1WorkpaperApp.tsx:521` | Setup is read-only for a provider admin, or after a 403. |
| `S1WorkpaperApp.tsx:2102` | Sign-off is read-only for a provider admin. |
| `S1WorkpaperApp.tsx:2272` | Verification decisions only for org admins and org members. |
| `S1WorkpaperApp.tsx:2125-2126` | The signed-in user in the sidebar, and Sign out. |
| `S1WorkpaperApp.tsx:2193` | The engagement picker in Setup. |
| `S1WorkpaperApp.tsx:2214-2216` | Setup's grid regions, vehicle reference and ZIP lookup. |
| `S1WorkpaperApp.tsx:2268` | Findings are saved to the server (the demo keeps them in the browser). |
| `S1WorkpaperApp.tsx:2386`, `:2555` | The summary-document view in Extraction review. |
| `S1WorkpaperApp.tsx:2529-2550` | The real page image (`BackendPageView`) and file content (`DocumentContentView`). |
| `S1WorkpaperApp.tsx:2587-2590` | Upload: Cancel, Retry failed, and the upload task list. |
| `S1WorkpaperApp.tsx:807` | Documents are read automatically after upload. |
| `S1WorkpaperApp.tsx:2014` | Coverage reads, and only if `SHOW_COVERAGE` is on (it is off: `constants/features.ts:8`). |
| `S1WorkpaperApp.tsx:2146` (added on branch `feat/engagement-switcher`, after `fc5f4915`) | "Switch engagement" in the sidebar lists the engagements and opens one. In the demo the button does nothing, as before. |
| `S1WorkpaperApp.tsx:524-528` and `:2158` (added on branch `feat/haul-1`, haul 1, after `fc5f4915`) | A provider admin's refused change reads "Provider admins can view but not change client engagements" instead of "Forbidden"; the sidebar's Account menu opens, with Sign out. The demo has no signed-in user: no account card, no provider admin. |

## C. Wiring: same screen, demo data or server data

These choose where data comes from or goes. The screen looks the same. In the demo, `lib/api.ts:41-44` sends
every API call to the in-browser demo backend (`features/s1/demo-backend`), so the demo runs the same
screens as staging.

`S1WorkpaperApp.tsx` lines: 244, 278, 280, 285, 318, 321, 327, 346, 348, 358, 364, 366, 379, 397, 402, 415,
439, 443, 452, 496, 560, 625, 626, 679, 766, 799, 810, 949, 1026, 1085, 1132, 1156, 1182, 1190, 1193,
1199, 1205, 1211, 1213, 1256, 1315, 1329, 1382, 1419, 1428, 1442, 1452, 1489, 1619, 1742, 1765, 1781, 1798,
1845, 1861, 1864, 1878, 1903, 1932, 1982, 2009, 2053, 2078, 2091, 2094, 2106, 2119, 2124, 2161, 2191, 2203,
2206, 2223, 2229, 2232, 2246, 2259, 2344, 2346, 2368, 2437, 2440, 2458, 2478, 2490, 2584.

Plus `app/page.tsx:22` and `middleware.ts:36` (the demo opens without the real sign-in) and
`lib/api.ts:41` (the demo backend).

## Not in the notes

The 6 Dec notes name only `allowAddValue` and `drawnWhole`. Also found:
- "Keep me signed in" is on the demo's sign-in page only (`DemoSignIn.tsx:69-72`). The report (section 3) lists it as a staging control.
- "Upload sample", Reset, the demo's fixed workpaper file and its kept state (part A).
- `STAGING_SCREENS` is always true (`S1WorkpaperApp.tsx:240`), so the conditions that use it (`:2148`, `:2305`, `:2386`, `:2555`) don't depend on it.
