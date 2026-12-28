# SDW Next Steps

Running backlog of SDW improvements that have been scoped but not yet
shipped. Organised by feature area. Each entry: what's missing, what
approach has been proposed, rough effort estimate, and the original
discussion context.

When an item lands, move it to an "Archive" section at the bottom with
a pointer to the branch / PR.

## Deployment (2026-12-28)

- **The image cannot build until these are on PyPI**, in this order: usdm4 0.31.0, usdm4_protocol 0.12.0 (local version still reads 0.12.0.a8-25), usdm4_fhir 0.18.0. PyPI on 2026-12-28 has 0.30.0, 0.11.0 and 0.16.0. raw_docx 0.17.0 is there. A push to main starts the Fly deploy, so publish first.
- **Golden files** were regenerated on 2026-12-28 against the local packages. The four M11 goldens hold `systemVersion` 0.12.0.a8-25, so regenerate them once more when usdm4_protocol is 0.12.0, before the SDW release.
- **AI in a deployed environment** needs `USE_AI=true` and `usdm4_protocol[ai]` in that build; the deploy `requirements.txt` carries neither.

## M11 validation

### 1b. Background execution for validation

**Problem:** `/validate/m11-docx` POST runs extraction + validation
synchronously. The browser spinner sits for 10–30s on a clean protocol
and longer with AI paths enabled. User can't walk away and return.

**Proposed approach:**

- A background-job model: the POST enqueues a job, returns immediately
  with a job-id page. The job-id page polls (or subscribes via
  websocket) for status updates. When complete, the findings table
  renders in place.
- Storage: job state (in-flight / complete / failed) + findings in
  SQLite alongside the existing study / version tables. A sparse new
  table `validation_job` keyed by uuid is probably the right granularity.
- Visibility: a "Validations" menu item listing recent jobs with their
  status, so the user can come back later and see completed ones.
- FastAPI has `BackgroundTasks` for simple cases but that still ties
  the response lifetime to the job lifetime; a real background worker
  (Dramatiq, RQ, Celery) or a simple thread-pool with persistent
  state is more appropriate for the 10–30s range.

**Effort:** medium-large. Schema change, a worker, a status page, a
polling/websocket UI. Interacts with the existing `DataFiles`
lifecycle.

**Context:** flagged by Dave as issue 1b during the April 2026
validation UX review.

### 3a. Annotated protocol render — polish (follow-up to ✅ below)

The annotated render now lives on the study-view Validation tab at
`/versions/{id}/validation` (it was moved out of the standalone
validate-docx flow so findings persisted at import time drive the same
rendering without a re-upload). Open polish items apply to that tab
and respect the project's JS-free stance (lesson 10):

- **Severity filter.** Hide info-level or warning-level markers via
  a CSS-only toggle (radio buttons + adjacent-sibling selectors
  scoped to the annotated-doc container). Lets a reviewer do an
  error-only triage pass without scrolling through info findings.
- **Jump-to-finding from the findings table.** Each finding row
  gets an anchor to its marker's element id; clicking scrolls the
  Annotated Protocol tab into view at that marker. Needs markers
  to carry a stable id per finding and the tab to be switchable via
  URL hash (`:target` CSS or plain `href="#tab-id"`).
- **Compact mobile layout.** Inline expansions push content down
  on narrow viewports; may want `max-width` constraints or an
  option to show finding panels below the rendered doc rather than
  inline.
- **Collapse-all / expand-all.** Removed in the JS cleanup pass.
  A CSS-only version is possible (form + radio buttons + scoped
  selectors) but not trivially accessible; defer until asked for.

## Compare view

### Section-by-section comparison across selected studies

**Problem:** `GET /studies/list` compares selected studies on three
fixed things only — title page, inclusion, exclusion (the three spec
sections in `usdm4_protocol`'s `sections.yaml`). There's no way to
pick an arbitrary M11 protocol section (Introduction, Objectives,
Study Design, …) and see it side-by-side across the selected
protocols. The single-study protocol page at
`/versions/{id}/protocol` already has a slide-in Table of Contents;
we want the same navigation in the compare view, where clicking a
section shows that section from every selected study.

**Assumption (confirmed with Dave 2026-06-21):** selected protocols
use M11 section numbering. Alignment keys on `sectionNumber`. We do
NOT attempt title-based fuzzy matching — it produces confident-but-
wrong pairings, worse than an honest gap.

**Proposed approach:**

- **Data layer already exists** — no new extraction logic.
  `StudyDefinitionDocumentVersion` (usdm4) provides
  `narrative_content_in_order()`, `find_narrative_content_by_number()`,
  and `NarrativeContent.content(narrative_content_item_map)` which
  renders one section's HTML (heading + body).
  `study_version.narrative_content_item_map()` gives the map.
- **Build the TOC server-side from narrative content, NOT from
  rendered headings.** The existing protocol-page TOC
  (`study_versions/protocol.html` `buildToc()`) scans the rendered
  document's `h1`–`h6` client-side — fine for one document, but it
  carries no stable cross-document key, so it's the wrong thing to
  reuse here. Instead walk each selected study's
  `narrative_content_in_order()` and build a section tree keyed on
  `sectionNumber`, using `level()` for indent. Union across the
  selected studies so a section present in one but missing in another
  still appears in the menu.
- **Reuse the offcanvas menu shell** (the `section_menu.html` toggle
  + offcanvas markup), but render the list server-side. Each entry is
  `hx-get="/studies/section?list_studies=...&section=<number>"`
  targeting the content pane — fetch-and-swap rather than the
  protocol page's in-page anchor jump.
- **New partial endpoint** `GET /studies/section` in `studies.py`:
  for each selected study, `find_narrative_content_by_number(section)`
  then `content(...)`. Render one column per study; missing section →
  the existing `NP: Not in protocol` treatment. Lazy — one section
  fetched per click, never all sections up front (heavy and pointless
  across multiple full protocols).
- **Layout** — reuse the column-per-study table and the
  `.overflow-auto section-div` wrapper from the title-page tab so wide
  section bodies scroll horizontally. Zero hand-written JS beyond the
  HTMX attributes (lesson 10).

**Effort:** medium. One router endpoint, one server-rendered TOC
partial, one section-content partial, template wiring into the
existing tabbed compare view. No schema change, no new extraction.

**Open follow-ups (defer):** only M11-origin studies have narrative
content — Excel/FHIR imports show empty columns; whose ordering drives
the unioned menu when sections differ; rendering cost if a section is
very large across many columns.

**Context:** flagged by Dave 2026-06-21, building on the existing
title-page/IE compare view. The protocol-page TOC he pointed at is
the UX target; the implementation diverges (server-side menu +
sectionNumber alignment) because the compare view needs cross-document
matching the heading-scan TOC can't provide.

## General

### "File accepted" banner — cleaner separation between foreground and background flows

**Problem:** `FormHandler._handle_file()` appends an informational
`"File '{filename}' accepted"` message to the `messages` list for every
uploaded file. That signal is genuinely useful on the background import
flows (the import runs asynchronously, so the user wants a "we got your
file" confirmation while the job kicks off), but it's pure noise on the
foreground validation flows — the user is already watching the
validation run in the foreground; they don't need a post-hoc banner
telling them we accepted the file they just uploaded and whose results
are now on screen.

**Current workaround:** `_strip_accepted_messages()` in
`app/routers/validate.py` filters any message ending in `" accepted"`
out of the list before it reaches the results templates, applied in
all three foreground helpers (`_process`, `_process_usdm_engine`,
`_process_m11_docx`). This works but feels crappy — we're papering
over an API that shouldn't have emitted the message in this context in
the first place, and string-matching on `" accepted"` is fragile.

**Proposed approach:**

- Split the message channel in `FormHandler` so callers can
  distinguish informational file-accepted signals from genuine
  operational messages (extraction failure, wrong type, etc.). Either
  a separate return value, or a structured message type with
  `kind={"informational", "operational"}`.
- Background imports surface the informational banner via their own
  toast / flash UX (ideally something nicer than "File 'X' accepted"
  buried in a warning banner — a success indicator tied to the import
  job card).
- Foreground validation flows ignore the informational channel
  entirely — no filter needed, no string matching, and the template
  only renders operational messages.

**Effort:** small-medium. `FormHandler` is a shared helper in the
`d4k_ms_base` package so the change either lives there or we keep
the split locally and translate at the boundary. Touches
`_handle_file()`, every caller that inspects `messages`, and the
background-import UX for whichever channel the banner moves into.

**Context:** flagged by Dave on 2026-04-21 after the foreground
validation filter landed as a tactical fix for the orange "File 'X'
accepted" banner appearing on `/validate/*` result pages.

### Study-level validation history

Currently every validation is a one-shot — re-upload, re-validate, no
persisted trail. When validation becomes background + persisted (1b),
the natural follow-on is a "validation history" view per study:
previous validations with timestamps, trend of findings over time,
diff between runs.

### Fix pytest-vs-dev-server database sharing

Both use the same SQLite DB through a module-level singleton, so
running pytest while the dev server is up wipes records the server
depends on (and vice-versa). Root cause documented in `claude.md`
under "Known issues". Proper fix: make `application_configuration` a
factory (not a module singleton) and defer engine creation until
inside the request / test context so `.test_env` loading in
`conftest.py` can take effect before the engine is built. Touches
`app/configuration/configuration.py` and `app/database/database.py`.

**Effort:** medium. Interacts with a lot of callers; migration
likely incremental (ship a factory, migrate routes one by one).

## Archive

### CDISC CORE cache on the mounted volume ✅

`CDISC_CORE_CACHE_PATH` env var added and threaded through
`Configuration`, every `USDM4(...)` call site, and the
`DataFiles.clean_and_tidy()` keep-list. Docker and `.env` pre-set it
to `/mount/core_cache`; Fly.io deployment docs updated to set it
under `/mnt/sdw_data`. Previously the cache landed in
`platformdirs.user_cache_dir()` (ephemeral in a container), forcing
a multi-minute cold-cache download on every container restart. See
lesson 15 in `docs/lessons_learned.md`.

### 1a. Download from validate view ✅

Shipped on branch `57-add-m11-validation`. All four formats (CSV,
JSON, Markdown, XLSX) are now server-side routes
(`/validate/m11-docx/download/{csv,json,md,xlsx}`). The template
emits a plain HTML `<form>` with four submit buttons using
`formaction` to target each route; shared formatter helper in
`app/utility/m11_findings_export.py`. **Zero JavaScript** — an
initial cut used client-side `Blob` generation for CSV/JSON/MD plus
a JSON-POST for XLSX, but was rewritten to server-only per the
project's JS-free stance (see `docs/lessons_learned.md` lesson 10).

### 2. Findings detail on compare view ✅

Shipped on branch `57-add-m11-validation` — native `<details>` per
cell with severity-coloured finding panels. The global Expand-all /
Collapse-all toggle was removed in the JS-free cleanup pass; users
click individual cells to expand.

### Original M11 validate view ✅

Original shipping of the dedicated `/validate/m11-docx` route — see
`docs/m11_validation.md`.

### Extraction-time findings surface in the compare view ✅

Shipped on branch `57-add-m11-validation`. `USDMJson.import_errors()`
reads the saved `errors.csv` from the study's `DataFiles` and rebuilds
an `Errors()` object, preserving the `error_type` tag and the `extra`
payload. `studies.py:study_list` passes it to `M11Validator` so
normalisation (`M11_010/011`) and contradiction (`M11_042`) findings
surface in the compare view the same way they do in the dedicated
validate view. Uses the existing on-disk CSV format — no schema
change.

### Annotated protocol render ✅

Originally shipped on branch `57-add-m11-validation` as a second tab
on the validate-docx results page. The annotated-document tab was
later moved out of the standalone flow and onto the study-view
Validation tab (see "Study-view Validation tab" below), which reads
the persisted `m11_validation` DataFiles file rather than re-running
the validator.

Pipeline:

- `usdm4_protocol` side — `M11Export._parse_elements` stamps each
  rendered element with `data-m11-element="<name>"`;
  `USDM4M11.to_html(usdm_path)` renders the wrapper without
  re-extraction.
- SDW side — `app/utility/m11_annotate.py::annotate()` walks the
  rendered HTML via BeautifulSoup and injects a native `<details>`
  marker inside each `[data-m11-element]` node carrying the rule id,
  message, and section inline in the `<details>` body. Unmatched
  findings come back in `AnnotatedDocument.unplaced` so the caller
  can surface them separately.
- UI — **zero JavaScript**. Native browser `<details>` handles
  expand/collapse and keyboard interaction. An earlier cut used a
  fixed side panel driven by JS; that was rewritten to inline
  `<details>` per the project's JS-free stance (see
  `docs/lessons_learned.md` lesson 10).

### Study-view Validation tab ✅

`/versions/{id}/validation` now renders Findings + Annotated Protocol
tabs for any M11-origin study, reading the `m11_validation` findings
file persisted at import time by `ImportM11.process()`. The Views
dropdown gates the entry behind `data.get('m11')` so non-M11 studies
never see it. Non-M11 or missing-file cases render explanatory empty
states rather than a 404. The compare view's per-cell findings read
from the same persisted file — the validator only runs once per study,
at import time. See `docs/m11_validation.md` for the full data flow.
