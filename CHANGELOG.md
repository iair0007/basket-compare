# Changelog

All notable changes to basket-compare. Versions follow `plugin.json`; each release is one commit and one tag.

## 2.7.0 - 2026-12-25

### Added
- **The split is explained.** A recommended split now shows the sum: everything at one store, minus what is cheaper at
  the other, plus the second delivery fee. A table lists each item that moves with both prices, and says how much of
  the saving rests on similar or estimated products.
- **Apply this split.** A button on the report types `/basket-compare:shop apply split <run>` into Claude Code (or copy
  the command). After a confirmation, `basket-shop fast split` adds the items at one store, reads the cart back, and
  removes from the other only what arrived. It never checks out.

## 2.6.1 - 2026-12-02

### Fixed
- CI: the Python 3.9 job runs on `ubuntu-22.04` (`ubuntu-latest` no longer has Python 3.9 builds).
- Dependabot groups the GitHub Actions updates into one pull request.
- Release workflow: can also be started by hand for an existing tag, and the release script pushes the tag on its own
  so the tag event starts it.

## 2.6.0 - 2026-12-02

### Changed
- **Product search finds more.** Candidates are ranked by how much of the asked name they show, 12 options per item
  and store are shown instead of 6, and a weak first answer triggers more queries: the other number of the word
  (singular or plural), single words and shorter names (some site searches only match whole words).
- **Stores are ranked on the whole list.** A price a store lacks is estimated from the other stores' prices, scaled
  by that store's price level, and marked "~"; the exact total on the shared items is shown beside it. Before, an
  item missing at one store dropped out of the comparison for every store, which could leave half of the basket's
  value out. A single cart may include estimated items; a split only buys an item at a store that sells it.
- A new store is learned automatically on its first run instead of being left out by default.

### Added
- **Delivery windows.** Adapters may have a read-only `slots` method (`basket-shop store slots <chain>`). `fill` reads
  the windows in parallel with the cart, so the report can say which stores deliver on the asked day, today and
  tomorrow included, and offers the nearest days when a day is full. New `learn_slots` mode teaches an existing
  adapter to read its store's windows.
- `tools/release.py` publishes a clean version commit (see CONTRIBUTING.md).

### Fixed
- A store's own produce code or product id (such as "134") was remembered as a barcode and sent to other stores,
  which returned unrelated products and hid the real one. Only real 8-14 digit barcodes are used now, and saved
  memory is cleaned on load.

## 2.5.0 - 2026-11-28

### Changed
- The plugin ships no store adapters: every user's adapters are learned on their own computer, so it works in any
  country. `adapters/README.md` holds the format and a generic skeleton.

### Added
- Prices are read in both number styles ("1.234,56 €", "$1,234.56"), multi-buy deals in many languages, currencies
  without cents and US-style dates.
- Postal code and country are passed to adapters; `basket-shop doctor` checks the computer and the setup.
- Offline end-to-end runs for three countries in the tests.

## 2.4.x - 2026-11-27 to 2026-11-28

### Fixed
- Wrong comparisons found in real runs: loose produce priced per piece instead of per kg, out-of-stock lines counted
  as free, "22%" read as a deal quantity, per-kg promotions ignored, delivery fees treated as free before a delivery
  time is chosen, dietary items matched with products that do not state the claim, and a plan that dropped a store
  whose fee was unknown. The report now refuses to build when a unit price cannot explain a line total.
- A cart on the wrong branch is moved to the branch that delivers to the user's city by itself.
- A second run on the same carts stops instead of mixing its changes in.

## 2.3.0 - 2026-11-27

### Changed
- Carts are filled by store adapters (scripts that call the store's own site API in the logged-in window) instead of
  a browsing agent for every store: minutes instead of an hour, and a fraction of the model cost.

## 2.0 to 2.2 - 2026-11-23 to 2026-11-24

### Added
- One browser per store through the Playwright CLI, login checks before a run, cart reconciliation, translated
  reports, product pictures and the demo run.

## 1.0.0 - 2026-11-23

- First version: fill a cart at each online supermarket in parallel from one list and compare the real totals.
