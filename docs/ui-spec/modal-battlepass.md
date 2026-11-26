# Screen pass: `battlepass.html`

## Inventory

| # | Control | Declared in | Touched by |
| --- | --- | --- | --- |
| 1 | btn-buy-battlepass | artifacts/dashboard/modals/battlepass.html:17 | artifacts/dashboard/js/modals/battlepass.js:4 |
| 2 | btn-claim-daily-xp | artifacts/dashboard/modals/battlepass.html:65 | artifacts/dashboard/js/modals/battlepass.js:5 |
| 3 | modal-battlepass | artifacts/dashboard/modals/battlepass.html:2 | artifacts/dashboard/js/modals/battlepass.js:6 |

Controls: 3; never touched: 0.

## Extraction

| Control | Trigger | Mockup behaviour | Required real behaviour | Undecided |
| --- | --- | --- | --- | --- |
| modal-battlepass | Shell button click | Adds open class; modal displays static season banner, level 12, 4,500/10,000 XP and four reward cards (artifacts/dashboard/js/modals/battlepass.js:8; artifacts/dashboard/modals/battlepass.html:7, artifacts/dashboard/modals/battlepass.html:12, artifacts/dashboard/modals/battlepass.html:22, artifacts/dashboard/modals/battlepass.html:32). | Fixture-only display; gap: progression and reward data if intended as a feature. | B1 |
| [data-close="modal-battlepass"] | Click x or Close | Shared handler removes open class (artifacts/dashboard/modals/battlepass.html:9, artifacts/dashboard/modals/battlepass.html:64; artifacts/dashboard/js/app.js:15). | Close modal. | |
| btn-buy-battlepass | Click | Alert claims pass activated; no purchase or activation (artifacts/dashboard/modals/battlepass.html:14; artifacts/dashboard/js/modals/battlepass.js:14). | Fixture-only; gap: real purchase and entitlement system. No spending authorized by this mockup. | B1 |
| btn-claim-daily-xp | Click | Changes button to Claimed! and disables it; displayed XP does not change (artifacts/dashboard/js/modals/battlepass.js:20; artifacts/dashboard/modals/battlepass.html:24). | Fixture-only; gap: persistent progression and claim rules. | B1 |
| .bp-tier-card | Display | Two claimed free tiers and two future pass/mythic tiers are static; no tier handler (artifacts/dashboard/modals/battlepass.html:33). | Fixture-only; gap: reward entitlement and claim data. | B1 |
| .bp-xp-bar / .bp-xp-fill | Display | Static level and XP text with styled bar; no progress calculation (artifacts/dashboard/modals/battlepass.html:22; artifacts/dashboard/css/modals/battlepass.css:49). | Fixture-only; gap: level and XP data. | B1 |

## Data this screen needs

| Field | Type | Source in mockup | Already in contracts? |
| --- | --- | --- | --- |
| Season, level, XP, rewards, claim state | static text and numbers | artifacts/dashboard/modals/battlepass.html:7, artifacts/dashboard/modals/battlepass.html:22, artifacts/dashboard/modals/battlepass.html:33 | No progression or reward Product API. |
| Offer, price, pass entitlement | static text | artifacts/dashboard/modals/battlepass.html:12 | No purchase or entitlement Product API. |

Visual source: artifacts/dashboard/css/modals/battlepass.css:2 and artifacts/dashboard/css/responsive.css:307.

## Simulation boundary

- [ ] Level, XP, claimed/future reward labels, offer and advertised effects are static copy (artifacts/dashboard/modals/battlepass.html:12, artifacts/dashboard/modals/battlepass.html:22, artifacts/dashboard/modals/battlepass.html:33).
- [ ] Purchase is only an alert; claim only changes button state in the current DOM, with no XP change or persistence (artifacts/dashboard/js/modals/battlepass.js:14, artifacts/dashboard/js/modals/battlepass.js:20).

## Undecided

| ID | Question | What it blocks |
| --- | --- | --- |
| B1 | Is Battle Pass a static Easter egg or a real progression, reward and purchase feature? | Whether progression, entitlement and payment behavior needs a product scope and contracts. |

## Gate

```sh
python3 "$MOCKUP_TO_SPEC_DIR/scripts/coverage.py" artifacts/dashboard docs/ui-spec --screen "battlepass.html" --list
```

- [ ] Gate green for this screen
- [ ] Every inventory ID appears once in the extraction table
- [ ] Every behaviour has a prototype citation
- [ ] Every simulation is listed
- [ ] Acceptance boxes remain unchecked
