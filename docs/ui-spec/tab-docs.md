# Screen pass: `docs.html`

## Inventory

| # | Control | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | `tab-docs` | `artifacts/dashboard/tabs/docs.html:1` | No direct ID lookup |
| 2 | `docs-list` | `artifacts/dashboard/tabs/docs.html:3` | `artifacts/dashboard/js/tabs/docs.js:3` |
| 3 | `active-doc-title` | `artifacts/dashboard/tabs/docs.html:8` | `artifacts/dashboard/js/tabs/docs.js:21` |
| 4 | `btn-toggle-raw` | `artifacts/dashboard/tabs/docs.html:10` | `artifacts/dashboard/js/tabs/docs.js:38` |
| 5 | `btn-copy-doc` | `artifacts/dashboard/tabs/docs.html:11` | `artifacts/dashboard/js/tabs/docs.js:39` |
| 6 | `doc-viewer-content` | `artifacts/dashboard/tabs/docs.html:14` | `artifacts/dashboard/js/tabs/docs.js:22` |

Controls: 6. Never directly touched by script: 1 (`tab-docs`).

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| `tab-docs` | Shell navigation | Docs section and two-column layout; no screen-specific handler (`artifacts/dashboard/tabs/docs.html:1`, `artifacts/dashboard/css/tabs/docs.css:2`). | Show through shell navigation. | |
| `docs-list` | Render | Renders in-memory document titles, selected class and ID; returns immediately if container absent (`artifacts/dashboard/js/tabs/docs.js:3`, `artifacts/dashboard/js/tabs/docs.js:6`). | Gap: Product document catalog and source. | Which documents should this screen expose? |
| `.doc-item[data-id]` generated | Click | Sets selected ID and rerenders list and viewer; div has click listener, no keyboard handler (`artifacts/dashboard/js/tabs/docs.js:6`, `artifacts/dashboard/js/tabs/docs.js:13`). | Select a document; preserve keyboard access. | |
| `active-doc-title` | Render | Uses selected document or first as fallback, only if both element and document exist; no update when none (`artifacts/dashboard/js/tabs/docs.js:20`). | Show selected document title when available. | |
| `btn-toggle-raw` | Click | Flips one in-memory boolean, rerenders; mode persists across document selection, defaults rendered (`artifacts/dashboard/js/tabs/docs.js:41`, `artifacts/dashboard/js/state.js:637`). | Offer raw and rendered views of available content. | |
| `btn-copy-doc` | Click | Finds exact selected ID only, calls clipboard write with raw content and immediately alerts success without awaiting or handling failure; no action if missing (`artifacts/dashboard/js/tabs/docs.js:48`). | Copy selected raw text; report actual clipboard outcome. | |
| `doc-viewer-content` | Render | If viewer and active document exist, raw uses escaped content inside pre; rendered assigns parser output to innerHTML; otherwise leaves previous content (`artifacts/dashboard/js/tabs/docs.js:20`, `artifacts/dashboard/js/tabs/docs.js:28`). | Render source safely; gap: document content source and supported formats. | |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Document ID, title and text content | strings | `artifacts/dashboard/js/state.js:615` | No general document catalog/content API. Task detail supplies artifact metadata; verified declared artifact bytes are downloadable, not arbitrary workspace files (`src/agent_harness/control_plane/product_api.py:1977`, `src/agent_harness/control_plane/product_api.py:2031`). |
| Selected document and raw mode | local ID and boolean | `artifacts/dashboard/js/state.js:637` | UI state, not a backend contract. |

## Simulation boundary

- [ ] Four documents are hardcoded strings, not reads of named files; their example Roles and claims are not approved product definitions (`artifacts/dashboard/js/state.js:615`).
- [ ] Raw rendering escapes ampersands and angle brackets. Rendered parser escapes source text before producing HTML and supports headings 1-3, unordered and ordered lists, paragraphs, bold and inline code; it is not a complete Markdown parser and does not read files (`artifacts/dashboard/js/state.js:732`, `artifacts/dashboard/js/state.js:742`, `artifacts/dashboard/js/state.js:776`, `artifacts/dashboard/js/state.js:800`). Document title is interpolated into list HTML without escaping (`artifacts/dashboard/js/tabs/docs.js:6`); actual content provenance and safe HTML handling require an explicit implementation boundary.
- [ ] Clipboard success alert is unconditional after invoking the promise (`artifacts/dashboard/js/tabs/docs.js:48`).

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| DOC1 | Which documents should this screen expose? | Document catalog, file/content boundary and available sources. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "docs.html" --list
```

- [ ] IDs occur once in the extraction table.
- [ ] Acceptance pending.
