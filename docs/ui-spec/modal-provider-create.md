# Screen pass: `provider-create.html`

## Inventory

All 29 IDs are declared in `artifacts/dashboard/modals/provider-create.html`; references below are in `artifacts/dashboard/js/modals/provider-modal.js` unless stated otherwise. Untouched: `method-segmented-group`, `provider-custom-headers`, `provider-timeout-input`.

| # | Control | Declared line | Touched by line |
| --- | --- | --- | --- |
| 1 | advanced-chevron | 166 | 339 |
| 2 | btn-oauth-authorize | 144 | 336 |
| 3 | btn-submit-add-provider | 195 | 211 |
| 4 | btn-test-provider-connection | 192 | 406 |
| 5 | btn-toggle-key-visibility | 119 | 399 |
| 6 | btn-toggle-provider-advanced | 165 | 401 |
| 7 | form-add-provider | 12 | 330 |
| 8 | method-option-api | 91 | 309 |
| 9 | method-option-oauth | 97 | 310 |
| 10 | method-segmented-group | 90 | no reference |
| 11 | modal-add-provider | 2 | 331 |
| 12 | oauth-status-text | 141 | 335 |
| 13 | provider-api-key | 118 | 400 |
| 14 | provider-custom-headers | 172 | no reference |
| 15 | provider-custom-model | 159 | 545 |
| 16 | provider-edit-id | 13 | 212 |
| 17 | provider-endpoint-input | 126 | 251 |
| 18 | provider-modal-title | 6 | 332 |
| 19 | provider-model-select | 152 | 253 |
| 20 | provider-name-error | 110 | 210 |
| 21 | provider-name-input | 109 | 209 |
| 22 | provider-oauth-profile | 134 | 254 |
| 23 | provider-preset-grid | 18 | 398 |
| 24 | provider-tag-input | 181 | 252 |
| 25 | provider-test-result | 188 | 301 |
| 26 | provider-timeout-input | 177 | no reference |
| 27 | section-api-fields | 114 | 311 |
| 28 | section-oauth-fields | 131 | 312 |
| 29 | section-provider-advanced | 169 | 338 |

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| modal-add-provider | Open | Add resets form, chooses DeepSeek/API; edit finds provider, resets, restores name/endpoint/tag and method, then opens (artifacts/dashboard/js/modals/provider-modal.js:329, artifacts/dashboard/js/modals/provider-modal.js:419). | Codex profile creation and login guidance exist; generic edit is a gap. | P1 |
| [data-close="modal-add-provider"] | Click close or Cancel | Removes open class via shared close handler (artifacts/dashboard/modals/provider-create.html:9, artifacts/dashboard/modals/provider-create.html:194; artifacts/dashboard/js/app.js:15). | Close without submission. | |
| provider-modal-title | Open | Shows add or configure title (artifacts/dashboard/js/modals/provider-modal.js:347, artifacts/dashboard/js/modals/provider-modal.js:424). | Identify operation. | |
| form-add-provider | Submit | Prevents default, validates name, updates or pushes in-memory connected provider, updates model catalog and rerenders (artifacts/dashboard/js/modals/provider-modal.js:533). | POST /api/v1/product/codex/profiles accepts only profile_id and display_name and creates disabled profile; gap: generic edit and other provider creation. | P1 |
| provider-edit-id | Open/submit | Hidden id selects update instead of timestamp-id create (artifacts/dashboard/js/modals/provider-modal.js:344, artifacts/dashboard/js/modals/provider-modal.js:547, artifacts/dashboard/js/modals/provider-modal.js:555). | Existing profile identity, not a secret; no generic update route. | |
| provider-preset-grid | Click preset card | Uses closest card's data-preset to populate fields and active card; does not change connection method (artifacts/dashboard/js/modals/provider-modal.js:244, artifacts/dashboard/js/modals/provider-modal.js:446). | Gap: non-Codex templates and configuration. | P1 |
| .preset-card[data-preset] | Click | Thirteen concrete preset keys: claude, codex, gemini, deepseek, qwen, ollama, groq, mistral, xai, openrouter, together, lmstudio, custom (artifacts/dashboard/modals/provider-create.html:19, artifacts/dashboard/modals/provider-create.html:24, artifacts/dashboard/modals/provider-create.html:29, artifacts/dashboard/modals/provider-create.html:34, artifacts/dashboard/modals/provider-create.html:39, artifacts/dashboard/modals/provider-create.html:44, artifacts/dashboard/modals/provider-create.html:49, artifacts/dashboard/modals/provider-create.html:54, artifacts/dashboard/modals/provider-create.html:59, artifacts/dashboard/modals/provider-create.html:64, artifacts/dashboard/modals/provider-create.html:69, artifacts/dashboard/modals/provider-create.html:74, artifacts/dashboard/modals/provider-create.html:79; artifacts/dashboard/js/modals/provider-modal.js:446). | Codex profile creation exists; other templates are fixture-only. | P1 |
| method-segmented-group | Display | Contains two hidden radio inputs; no handler on group itself (artifacts/dashboard/modals/provider-create.html:90). | Gap: generic method configuration. | P1 |
| method-option-api | Click | Selects API styling and displays API section (artifacts/dashboard/js/modals/provider-modal.js:307, artifacts/dashboard/js/modals/provider-modal.js:460). | Gap: API key provider setup. | P1 |
| method-option-oauth | Click | Selects OAuth styling and displays OAuth section (artifacts/dashboard/js/modals/provider-modal.js:307, artifacts/dashboard/js/modals/provider-modal.js:463). | Codex terminal login guidance, not simulated browser authorization. | |
| section-api-fields | Method switch | Shows API key and endpoint for API; hides for OAuth (artifacts/dashboard/js/modals/provider-modal.js:314). | Gap: generic API configuration and secret provisioning. | P1 |
| section-oauth-fields | Method switch | Shows profile selector and authorization action for OAuth (artifacts/dashboard/js/modals/provider-modal.js:319). | Codex terminal login guidance; generic OAuth is a gap. | P1 |
| provider-name-input | Input/blur | Required text, trimmed and checked case-insensitively against other fixture names; blank returns false; duplicate disables submit (artifacts/dashboard/modals/provider-create.html:109; artifacts/dashboard/js/modals/provider-modal.js:208, artifacts/dashboard/js/modals/provider-modal.js:413). | Codex create accepts display_name; server validates independently. | |
| provider-name-error | Validation | Displays duplicate-name message; hidden for blank or unique (artifacts/dashboard/js/modals/provider-modal.js:218). | Show actual server validation/conflict errors. | |
| provider-api-key | Input | Password field; only type is read for visibility, submit never reads its value (artifacts/dashboard/modals/provider-create.html:116; artifacts/dashboard/js/modals/provider-modal.js:467, artifacts/dashboard/js/modals/provider-modal.js:533). The storage claim in markup is unsupported. | Gap: generic secret provisioning; Codex create accepts no credential. | P1 |
| btn-toggle-key-visibility | Click | Toggles password/text and icon (artifacts/dashboard/js/modals/provider-modal.js:467). | Gap: generic secret entry. | P1 |
| provider-endpoint-input | Input/preset | Preset fills endpoint; submit stores trimmed value in memory (artifacts/dashboard/js/modals/provider-modal.js:269, artifacts/dashboard/js/modals/provider-modal.js:546, artifacts/dashboard/js/modals/provider-modal.js:553, artifacts/dashboard/js/modals/provider-modal.js:564). | Gap: generic endpoint editing; Codex create does not accept it. | P1 |
| provider-oauth-profile | Select | Preset populates fixture options; submit never reads selection (artifacts/dashboard/js/modals/provider-modal.js:284, artifacts/dashboard/js/modals/provider-modal.js:533). | Gap: generic OAuth selection; Codex login is terminal-directed. | P1 |
| btn-oauth-authorize | Click | Disables button, waits 700ms, sets in-memory authorized flag and success text (artifacts/dashboard/js/modals/provider-modal.js:491). | Codex login returns terminal command; observe and verify separately, never claim timer authentication. | |
| oauth-status-text | Open/authorize | Edit derives authenticated text from fixture connected status and method; timer sets success (artifacts/dashboard/js/modals/provider-modal.js:374, artifacts/dashboard/js/modals/provider-modal.js:491). | Show recorded credential state and operation outcome, not invented success. | |
| provider-model-select | Select/preset | Preset creates options; submit reads selected model but registers preset list, using selected model only if list empty (artifacts/dashboard/js/modals/provider-modal.js:278, artifacts/dashboard/js/modals/provider-modal.js:549, artifacts/dashboard/js/modals/provider-modal.js:593). | Gap: editable model routing Product API. | P1 |
| provider-custom-model | Input | Nonempty value overrides selectedModel and is prepended to fixture model list if absent (artifacts/dashboard/js/modals/provider-modal.js:545, artifacts/dashboard/js/modals/provider-modal.js:549, artifacts/dashboard/js/modals/provider-modal.js:598). | Gap: custom model routing. | P1 |
| btn-toggle-provider-advanced | Click | Toggles advanced section and chevron (artifacts/dashboard/js/modals/provider-modal.js:480). | Toggle visibility. | |
| advanced-chevron | Toggle | Shows right/down marker for collapsed/expanded (artifacts/dashboard/js/modals/provider-modal.js:483). | Display state. | |
| section-provider-advanced | Toggle/open | Hidden on add/edit; expanded by button (artifacts/dashboard/js/modals/provider-modal.js:385, artifacts/dashboard/js/modals/provider-modal.js:437, artifacts/dashboard/js/modals/provider-modal.js:480). | Display group. | |
| provider-custom-headers | Input | JSON text input; no script reference or submit read (artifacts/dashboard/modals/provider-create.html:170; artifacts/dashboard/js/modals/provider-modal.js:533). | Gap: headers configuration. | P1 |
| provider-timeout-input | Input | Number defaults to 60, min 5 max 600; no script reference or submit read (artifacts/dashboard/modals/provider-create.html:175; artifacts/dashboard/js/modals/provider-modal.js:533). | Gap: timeout configuration. | P1 |
| provider-tag-input | Input/preset | Preset fills tag, submit stores trimmed tag or method-derived default in memory (artifacts/dashboard/js/modals/provider-modal.js:270, artifacts/dashboard/js/modals/provider-modal.js:552, artifacts/dashboard/js/modals/provider-modal.js:562, artifacts/dashboard/js/modals/provider-modal.js:585). | Gap: profile card category. | P1 |
| btn-test-provider-connection | Click | Disables button for 550ms and displays canned 200 with random 35-94ms latency (artifacts/dashboard/js/modals/provider-modal.js:510). | Codex verify is explicit non-turn authentication check, can be unavailable; it is not a generic handshake test. | |
| provider-test-result | Test/preset | Shows simulated success; preset and open hide it (artifacts/dashboard/js/modals/provider-modal.js:300, artifacts/dashboard/js/modals/provider-modal.js:385, artifacts/dashboard/js/modals/provider-modal.js:520). | Display actual outcome or error; no invented latency. | |
| btn-submit-add-provider | Submit | Native submit runs form handler; duplicate name disables it; save marks fixture connected regardless of authorization (artifacts/dashboard/js/modals/provider-modal.js:228, artifacts/dashboard/js/modals/provider-modal.js:533, artifacts/dashboard/js/modals/provider-modal.js:555). | Codex creation produces disabled profile with credit use off; show terminal command and no claimed connection. | |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Name and edit identity | strings | artifacts/dashboard/modals/provider-create.html:13, artifacts/dashboard/modals/provider-create.html:109 | Codex create accepts `profile_id`, `display_name` only; generic edit is a gap. |
| Preset, method, endpoint, tag, models, OAuth profile | strings and lists | artifacts/dashboard/js/modals/provider-modal.js:3, artifacts/dashboard/js/modals/provider-modal.js:244 | Gap: generic provider configuration Product API. |
| Key, headers, timeout | password, JSON text, number | artifacts/dashboard/modals/provider-create.html:118, artifacts/dashboard/modals/provider-create.html:171, artifacts/dashboard/modals/provider-create.html:176 | No generic API contract; these are not submitted by prototype. |
| Authentication, test outcome | status | artifacts/dashboard/js/modals/provider-modal.js:374, artifacts/dashboard/js/modals/provider-modal.js:491, artifacts/dashboard/js/modals/provider-modal.js:510 | Codex credential/observation/verification responses exist; prototype success is simulated. |

Existing API: `src/agent_harness/control_plane/product_api.py:317` and `:1771`: create body is strict `{profile_id, display_name}`, response includes disabled, credit off, ABSENT credential and terminal command with process_started false. Login returns terminal command; observe is metadata reconciliation without provider call; verify is a separate non-turn check and can be unavailable. Enable requires eligibility; credit-use only supports `{allowed: false}`. Quota can be unknown. No endpoint was called. Styles: artifacts/dashboard/css/modals/modals.css:2, artifacts/dashboard/css/modals/modals.css:193, artifacts/dashboard/css/modals/modals.css:257.

## Simulation boundary

- [ ] Presets, profile options and models are hardcoded (artifacts/dashboard/js/modals/provider-modal.js:3).
- [ ] OAuth uses a 700ms timer, no authorization; handshake uses a 550ms timer and random latency, no request (artifacts/dashboard/js/modals/provider-modal.js:491, artifacts/dashboard/js/modals/provider-modal.js:510).
- [ ] Save sets connected and modifies in-memory arrays/catalog only, without using key, OAuth selection, headers or timeout (artifacts/dashboard/js/modals/provider-modal.js:533).
- [ ] Edit treats fixture connected status as authentication (artifacts/dashboard/js/modals/provider-modal.js:374).

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| P1 | What scope should non-Codex provider templates and their configuration have? | Generic provider implementation beyond existing Codex profile API. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "provider-create.html" --list
```

- [ ] Gate green for this screen
- [ ] Every inventory ID appears once in the extraction table
- [ ] Every behaviour has a prototype citation
- [ ] Every simulation is listed
- [ ] Acceptance boxes remain unchecked
