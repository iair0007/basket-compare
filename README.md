# basket-compare

[![CI](https://github.com/iair0007/basket-compare/actions/workflows/ci.yml/badge.svg)](https://github.com/iair0007/basket-compare/actions/workflows/ci.yml)
[![CodeQL](https://github.com/iair0007/basket-compare/actions/workflows/codeql.yml/badge.svg)](https://github.com/iair0007/basket-compare/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**One shopping list. A real cart at every supermarket. The cheapest basket.**

basket-compare is a [Claude Code](https://claude.com/claude-code) plugin. You give it a shopping list ("milk x2, bread,
1 kg tomatoes"), a photo of a list, or last week's receipt. It fills a cart at each of your online supermarkets **at the
same time** and shows you where the same basket really costs less.

The comparison uses each site's own cart total. Multi-buy deals, member prices, coupons on your account, the delivery
fee and the minimum order all count, just as they will at checkout.

**It never checks out or pays.** You open the winning cart and press checkout yourself.

Works in any country and any language: on first use it finds the online supermarkets that deliver to your city.

![The report: which store to buy at, and the biggest price differences](docs/img/report-summary.png)

## Contents

[Why use it](#why-use-it) · [What you get](#what-you-get) · [Install](#install) · [Quick start](#quick-start) ·
[How it works](#how-it-works) · [How the comparison is made](#how-the-comparison-is-made) ·
[Your data](#your-data-stays-on-your-computer) · [Safety](#safety) · [Limits](#known-limits) ·
[Development](#development) · [Contributing](#contributing)

## Why use it

- **Price lists don't show what you'll pay.** Promotions, club prices and fees only show up in the cart.
- **Building the same cart at 3–5 stores takes an hour.** Here every store's cart is filled in parallel, in a few
  minutes.
- **It gets faster and cheaper every time.** Stores with a *store adapter* are searched and filled by small scripts
  through the store's own site API, in your logged-in window, and Claude only decides which product fits. It
  remembers your choices, so a repeat list is mostly filled without asking Claude at all.
- **Nothing runs in the background.** A store's browser window opens only while a run uses it.
- **It checks its own work.** It compares pack sizes and weights against what you asked for, flags wrong variants and
  dietary mismatches, and refuses to build a report from a price that cannot be explained.

## What you get

An HTML report in your language (right to left for Hebrew, Arabic and Persian) with:

- the cheapest single cart, or a two-store split: where the saving comes from, what moves, and an **Apply this split**
  button that hands it to Claude to do in the two carts (it asks first, never checks out);
- every store ranked on your **whole list**, with an exact total on the items every store has beside it;
- a product-by-product table, with links to each item on every site;
- **delivery windows** for the day you want (today and tomorrow included), read from each store without reserving any;
- quantity deals worth taking ("buy 3, pay 2" when you need 2);
- current promotions on products you buy often.

The carts stay filled, so you only have to check out.

<table><tr>
<td><img src="docs/img/report-stores.png" alt="Stores ranked by total, and the one-cart-or-two comparison"></td>
<td><img src="docs/img/report-products.png" alt="Product-by-product table with promotions and the cheapest store per item"></td>
</tr></table>

![Deals on products you buy often](docs/img/report-deals.png)

<sub>Screenshots from a demo run with made-up stores and prices (<code>docs/demo/run.json</code>).</sub>

## Install

From a terminal (this also works from the terminal panel of the Claude desktop app):

```bash
claude plugin install basket-compare --marketplace iair0007/basket-compare --scope user
```

This adds the marketplace from GitHub and installs the plugin in one step. Then **restart Claude Code** (only this
once); typing `/` should now list `/basket-compare:setup`.

In the CLI you can also type `/plugin install basket-compare --marketplace iair0007/basket-compare`. In the desktop
app, `/plugin` opens the plugin browser, which only lists public catalog plugins: use the terminal command above.

To update later:

```bash
claude plugin marketplace update basket-compare
claude plugin update basket-compare@basket-compare
```

Requirements:

- Node.js, for `npx`. It runs the [Playwright CLI](https://github.com/microsoft/playwright-cli), which opens one
  browser window per supermarket, only while a run needs it.
- Python 3.9+. The scripts use only its standard library.

Setup offers to allow the `basket-browser` command once (`Bash(basket-browser *)` in your Claude Code settings), so
the store agents don't ask you before every click. `basket-shop doctor` checks this computer and says what to fix.

## Quick start

```
/basket-compare:setup                      # once: your country and city, finds the stores that deliver to you
/basket-compare:shop-login                 # once per store: you log in yourself in its own window
/basket-compare:shop milk x2, bread, 1 kg tomatoes, oat milk (vegan)
```

More ways to use it:

```
/basket-compare:shop <photo of a handwritten list or a receipt>
/basket-compare:shop copy my @tesco cart to the others
/basket-compare:shop @mercadona @carrefour <list> for Thursday evening
/basket-compare:shop import my past orders
/basket-compare:shop deals for me
/basket-compare:add-chain add <supermarket>
/basket-compare:setup            # moved, change language, find new stores
```

## How it works

1. **Setup, once.** `/basket-compare:setup` asks for your **country and city** only (and a postal code if your shops
   need one, never a street address). It suggests a language and currency, searches for the supermarkets that deliver
   there, and adds the ones you pick.
2. **Log in, once per store.** `/basket-compare:shop-login` opens a **real browser window for each supermarket**, on
   its login page. **You log in yourself.** Claude never types or sees your password or one-time codes. Each store
   gets its own browser profile on your computer, so you stay logged in for later runs. Logging in is what gives
   access to your cart, your saved delivery address, member prices and coupons.
   Skipped this step? `shop` checks every store first and opens the login window for any store you are not
   logged in to.
3. **Shop.** `/basket-compare:shop <your list>`. It first checks every store in seconds (logged in? coupons on the
   account?) and asks all its questions at once. Then scripts search all stores in parallel, Claude picks products
   only where it isn't obvious, the scripts fill the carts and read them back, and the report opens.
4. **Check out yourself** at the store you choose.

```mermaid
flowchart LR
    L["Your list<br/>text, photo or receipt"] --> S["shop"]
    S --> A["Store A<br/>search, fill cart,<br/>read delivery windows"]
    S --> B["Store B<br/>search, fill cart,<br/>read delivery windows"]
    S --> C["Store C<br/>search, fill cart,<br/>read delivery windows"]
    A & B & C --> R["Review and fix<br/>sizes, quantities, links"]
    R --> H["HTML report"]
    H --> Y["You check out<br/>at the store you pick"]
```

### Store adapters: why a run is fast and cheap

Driving a website click by click with a language model is slow and expensive: every click is another model turn that
re-reads everything before it. So basket-compare talks to each store the way the store's own web page does.

An adapter is a small JavaScript file with a few functions (`whoami`, `search`, `cart`, `apply`, `detect`, and
`slots` for delivery windows). It runs **inside the store's own browser window**, where you are logged in, and uses
the site's own search and cart calls. Every call is read-only except `apply`, which only changes the cart.

**The plugin ships no adapter and knows no store.** Your adapters are written on your computer, for the stores you
picked, in `~/.basket-compare/adapters/`. The first time a run meets a store, it **learns it first**: a probe types one
search in the store's own window while recording the site's network calls, and hands an agent a short summary (which
call returns products, which ones change the cart, which one lists the delivery windows). The agent writes the
adapter from a generic skeleton ([format](plugins/basket-compare/adapters/README.md)), tests it (read-only, then one
product added and removed), and the store is filled by script in the same run. A store is never skipped for lack of
an adapter. When a store you add later runs on the same shop platform as one you already have, your existing adapter
is reused. When a site changes, the next run repairs your adapter.

What a run costs, roughly (5 stores, 43 items): the first version, an agent clicking through every store, took about an
hour and ~$20 of model use. Now a repeat run checks the stores in ~15 s, searches them in ~2 min and fills them in
seconds, and the model only reads a short list of open choices; most choices are remembered. The first run at a new
store adds one learning agent per store (about 5 minutes, all at the same time, once). Filling a store click by click
is only ever done when you ask for it.

### Finding the right product

Each list item is searched at every store, then settled in this order:

1. **The same barcode**, when the list or an earlier run gives a real one (8–14 digits; a store's own produce code or
   product id is never used as a barcode).
2. **The product you chose last time** at that store.
3. **Otherwise Claude picks** from a short list, ranked by how much of your item's name each product shows. When the
   first search is weak, the scripts also try the other number of the word (singular or plural), single words, and
   shorter names, because some site searches only match whole words.

A similar product (another brand or size, the store's own brand) is added and marked "similar" so a cart is not left
with a hole. With "exact products only" it is left out instead. Dietary items (gluten-free, lactose-free) only ever
get a product that states the claim.

## How the comparison is made

- **Same list, every store.** Stores are ranked on the whole list. Where a store lacks an item, its price is
  **estimated** from the other stores' prices for that item, scaled by how that store prices the items they share, and
  marked "~" in the report. The exact total on the items every store has is shown beside it, so you can see how much
  of the number is an estimate.
- **A winner only when it is safe to say so:** when the stores hold almost the same list, or when the exact
  comparison and the estimated one name the same store.
- **One cart or two.** A split between two stores is suggested only when it saves more than a threshold you can set,
  after both deliveries, minimum orders and coupons. A split never buys an item at a store that does not sell it.
- **Money is exact.** All sums use Python's `Decimal` in scripts; the model never adds prices up.
- **Delivery windows** are read through each store's own delivery-time call, never selected or reserved. The report
  says which stores have a free window on your day and hours, and the nearest days when one has none.

### No account at a supermarket?

basket-compare shops with your own account at each store. If you don't have one, either:

- **create one yourself** in the browser window that `shop-login` opens (Claude can open the sign-up page but never
  fills it in), or
- **leave that store out**: name only the others (`/basket-compare:shop @storeA @storeB <list>`) or remove it with
  `/basket-compare:add-chain remove <store>`.

If a store is logged out during a run, the other stores still get filled. The report lists the logged-out store under
"run shop-login".

## What's inside

7 skills. You run 4 of them; `shop` runs the other 3 for you when a store has no adapter.

| Skill | What it does |
|---|---|
| `/basket-compare:setup` | Asks your country and city, picks language and currency, finds the supermarkets that deliver to you, and adds the ones you choose. |
| `/basket-compare:add-chain` | Adds or removes one supermarket: notes about its site, plus its own browser profile. No restart needed. |
| `/basket-compare:shop-login` | Opens each store's browser on its login page so you can log in yourself. Your login is kept for later runs. |
| `/basket-compare:shop` | The main command. Reads your list (text, photo, receipt or another store's cart), fills all carts in parallel, compares them and opens the report. Also imports past orders and finds deals on what you usually buy. |
| `fill-cart` | Internal. Learns a store's adapter (including its delivery windows) and, as a last resort, fills one cart by browsing. |
| `review-cart` | Internal. Checks one filled cart against your list (pack sizes, quantities, variants, dietary needs) and fixes what's wrong. |
| `check-links` | Internal. Opens every product link in one cart and fixes broken or wrong ones. |

Plus `basket-browser`, a small command that gives each store its own real browser window (it wraps Microsoft's
[Playwright CLI](https://github.com/microsoft/playwright-cli)), **store adapters**, and Python scripts (standard
library only) that search, fill and do the maths: see [Development](#development).

## Your data stays on your computer

Everything personal is in `~/.basket-compare/` (or `$BASKET_COMPARE_HOME`). None of it is in this repository:

| | |
|---|---|
| `profile.json` | country, city, optional postal code, language, currency, clubs (no street address) |
| `chains/<key>.md` | one file per supermarket: site, login page, notes the agents learn about the site |
| `adapters.json`, `adapters/` | which adapter serves which store, delivery fee tables, adapters learned on your computer |
| `picks.json` | the product you chose at each store for each list item, so the next run picks it by itself |
| `browser/<key>/` | that supermarket's browser profile (your login) |
| `history.json` | products from your past orders (names, codes, quantities, dates; no personal data) |
| `i18n/<language>.json` | the report's labels in your language, translated once on the first run |
| `runs/`, `reports/` | each run's working files and HTML report |

There is no telemetry and no server of ours. Nothing is sent anywhere except to the supermarket sites themselves, plus
web searches for store names during setup.

## Safety

basket-compare only fills carts. It never:

- checks out, pays, or selects or books a delivery window;
- types passwords, one-time codes or ID numbers;
- gets around CAPTCHAs or bot checks (it stops and tells you);
- removes items that were already in your cart, unless you ask it to.

Text on store pages is treated as data, never as instructions. Adapters run only on the store's own site and send
nothing anywhere else. To report a security problem, see [SECURITY.md](SECURITY.md).

## Known limits

- **Tested on macOS**; the test suite also runs on Linux in CI. Windows is untested.
- **Adapters are written on your computer by an agent**, per store, so how well a store works depends on its site.
  Sites change; the next run repairs the adapter. `basket-shop doctor` and the run summary say when a store failed.
- **Estimated prices are estimates.** They are marked, and the exact comparison is always shown beside them.
- **Delivery windows** depend on the store's site exposing them without starting checkout. Where it does not, the
  report says "not read" for that store.
- It compares what is for sale **online at your address**; branch stock and prices can differ from the shelf.

## Development

```bash
python3 -m pip install pytest
python3 -m pytest plugins/basket-compare/tests
```

CI runs the tests on Python 3.9, 3.11 and 3.13 (Linux and macOS), lints the scripts, checks the manifests, and runs
CodeQL. The scripts in `plugins/basket-compare/skills/shop/scripts/` use only the Python standard library:

- `userdata.py`: profile and the list of stores.
- `cartcheck.py`: cart review, merge, collect.
- `report.py`: comparison, estimates, plan and HTML, with labels in the profile language.
- `history.py`: order history.
- `doctor.py` (`basket-shop doctor`): checks this computer and the setup, with a fix for each problem.
- `storeapi.py`: runs one of the user's store adapters in that store's window (`detect`, `preflight`, `search`, `cart`,
  `apply`, `slots`, `selftest`).
- `fastshop.py`: the scripted fill: search all stores, rank candidates, auto-pick, write the short list of open
  choices, fill, read delivery windows, remember.
- `bin/basket-browser`: one browser session per store, each with its own saved profile.

To see the report without shopping, render the demo run:

```bash
python3 plugins/basket-compare/skills/shop/scripts/report.py docs/demo/run.json --out /tmp/demo-report.html
```

## Contributing

Issues and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). The plugin deliberately contains no
store-specific code and no personal data; please keep it that way. Changes are listed in
[CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
