# 🛒 basket-compare

**One shopping list. A real cart at every supermarket. The cheapest basket.**

basket-compare is a plugin for [Claude Code](https://claude.com/claude-code). You give it your shopping list, and it
fills a real cart at each of your online supermarkets **at the same time**. Then it shows you, product by product,
where the same basket really costs less.

```
/basket-compare:shop milk x2, sourdough bread, 1 kg tomatoes, eggs, oat milk (vegan)
```

A few minutes later the carts are filled and a report opens in your browser:

![The report: which store to buy at, and the biggest price differences](docs/img/report-summary.png)

**It never checks out and never pays.** You open the winning cart, take a look, and press checkout yourself.

Works in **any country and any language**. The first time, it asks where you live, finds the online supermarkets
that deliver there, and sets itself up for them.

---

## Why you'll like it

- **You see what you'll really pay.** Price lists and comparison sites miss what only shows up in the cart:
  "2 for 1" deals, member prices, coupons on your account, delivery fees and minimum orders. basket-compare reads
  the real cart total at each store.
- **No more building the same cart three times.** Every store's cart is filled in parallel.
- **It gets faster every time.** It learns how each of your stores works and remembers the products you pick, so a
  repeat list is filled in a couple of minutes, mostly by small scripts.
- **It checks its own work.** It compares pack sizes and weights with what you asked for, flags a wrong variant or a
  missing "gluten-free", and catches a price that looks wrong before it reaches the comparison.
- **It speaks your language.** The report comes in your language and currency, right to left where needed.

## What you get

An HTML report with:

- **the cheapest single cart**, or a split between two stores when that saves enough, with what to remove from each;
- **every store side by side**, delivery fee and minimum order included;

![Stores ranked by total, and the one-cart-or-two comparison](docs/img/report-stores.png)

- **a product-by-product table**, with a link to each item on every site and the cheapest store for each;

![Product-by-product table with promotions and the cheapest store per item](docs/img/report-products.png)

- **deals worth taking** ("buy 3, pay 2" when you need 2), and **today's promotions on things you often buy**;

![Deals on products you buy often](docs/img/report-deals.png)

- delivery windows for the day you want, and a list of anything to check before you order.

The carts stay filled, so all that's left is checking out.

<sub>Screenshots from a demo with made-up stores and prices (<code>docs/demo/run.json</code>).</sub>

---

## Get started in 3 steps

### 1. Install

You need [Claude Code](https://claude.com/claude-code), [Node.js](https://nodejs.org) (LTS) and Python 3.9 or newer
(tested on macOS; Linux should work). In a terminal:

```bash
claude plugin install basket-compare --marketplace iair0007/basket-compare --scope user
```

Restart Claude Code once. Typing `/` should now show `/basket-compare:setup`.

### 2. Set up your area (once)

```
/basket-compare:setup
```

It asks for your **country and city** (and a postal code where shops need one, never a street address). It suggests
your language and currency, searches for the online supermarkets that deliver to you, and lets you tick the ones you
want.

### 3. Log in and shop

```
/basket-compare:shop-login
```

A **real browser window opens for each supermarket**. You log in yourself; Claude never sees or types your passwords
or codes. Each store keeps its own browser profile on your computer, so you stay logged in next time.

Then shop:

```
/basket-compare:shop <your list>
```

That's it. If something is missing on your computer, run `basket-shop doctor`: it checks everything and tells you
what to fix.

---

## More things to try

```
/basket-compare:shop <photo of a handwritten list or a receipt>
/basket-compare:shop copy my @tesco cart to the others
/basket-compare:shop @mercadona @lidl <list> for Thursday evening
/basket-compare:shop only exact products: <list>
/basket-compare:shop I have a 10 off coupon at Asda over 60: <list>
/basket-compare:shop import my past orders
/basket-compare:shop deals for me
/basket-compare:add-chain add <supermarket>
/basket-compare:setup            # moved house, change language, look for new stores
```

You can write your list in any language, as text, a photo or a receipt.

---

## How it works

1. **Checks every store first** (a few seconds): logged in? coupons on the account? the right delivery area? Any
   question it needs is asked right at the start, all together, so you can walk away.
2. **Searches all stores at once** and picks the obvious matches by itself: the same barcode, the product you chose
   last time, an exact name. Claude only decides the few that aren't obvious.
3. **Fills each cart** through the store's own website, in that store's logged-in window, and reads the cart back.
4. **Reviews the carts**: quantities, pack sizes, variants, dietary needs, prices that look wrong.
5. **Compares the same products everywhere**, with each store's own totals, deals and delivery fees, and opens the
   report.

**Each store is learned once.** The first time a run meets one of your stores, it spends a few minutes learning how
that site searches and changes its cart, and writes a small script for it on your computer
(`~/.basket-compare/adapters/`). From then on that store is filled by script in seconds. If a site changes, the next
run repairs its script.

**How long it takes**

| | Time |
|---|---|
| First run with new stores (learns each store once, all at the same time) | about 10–15 minutes |
| Every run after that | about 2–5 minutes |

Most of a repeat run is done by scripts, not by the model, so it uses little of your Claude usage. If a store
can't be learned, the run asks you at the start: leave that store out this time, or fill it by browsing page by page
(slower, and uses more).

---

## Works anywhere

Nothing about any country or store is built into the plugin. Everything comes from your own setup:

- **any language** for your list, the searches and the report;
- **any currency**, with its own way of writing prices: `$1,234.56`, `1.234,56 €`, `$ 1.250`, `¥1,235`;
- **local units and dates**: kilos or pounds, day/month or month/day;
- **local deal wording**: "2 for $5", "BOGO", "3x2", "2ª unidad al 50%", "Llevá 3 pagá 2", "2 za 10 zł" and many more;
- **dietary needs** in many languages: gluten-free, lactose-free, sugar-free, vegan.

---

## Your data stays on your computer

Everything personal lives in `~/.basket-compare/` (or wherever `$BASKET_COMPARE_HOME` points):

| | |
|---|---|
| `profile.json` | country, city, optional postal code, language, currency, loyalty clubs. Never a street address. |
| `chains/` | one file per supermarket: its site and what was learned about it |
| `adapters/`, `adapters.json` | the scripts learned for your stores, and their delivery fees |
| `picks.json` | the product you chose at each store, so the next run picks it by itself |
| `browser/` | each supermarket's browser profile (your logins) |
| `history.json` | products from your past orders, for "deals for you" |
| `runs/`, `reports/` | each run's working files and report |

Nothing is sent anywhere except to the supermarket sites themselves, plus web searches for store names during setup.

## Safety

basket-compare only fills carts. It never:

- checks out, pays or books a delivery slot;
- types passwords, one-time codes or ID numbers;
- gets around CAPTCHAs or bot checks (it stops and asks you to do it in the window);
- removes items you already had in a cart without listing them, with links, so you can put them back ("put them
  back" does it for you).

Text on store pages is treated as data, never as instructions.

---

## Questions

**No account at one of the supermarkets?** Create one on its site and run `/basket-compare:shop-login @<store>`, or
just leave that store out: `/basket-compare:shop @storeA @storeB <list>`.

**A store logged me out.** The other stores are still filled, and the report tells you which one needs
`/basket-compare:shop-login`.

**My supermarket isn't on the list.** `/basket-compare:add-chain add <supermarket>`. It's learned on its first run.

**Something doesn't work.** Run `basket-shop doctor` in a terminal. It checks Python, Node.js, your setup and your
store logins, and gives one fix per problem.

**Can I let it run without asking me before every command?** Setup offers to allow the plugin's own two commands
(`basket-browser` and `basket-shop`) in your Claude Code settings. Nothing else is allowed.

---

## For developers

```
plugins/basket-compare/
  skills/       setup, add-chain, shop-login, shop (what you run) + fill-cart, review-cart, check-links (used by shop)
  skills/shop/scripts/   Python, standard library only: search, fill, review, compare, report
  bin/          basket-browser (one real browser per store, via the Playwright CLI), basket-shop
  adapters/     the format of a store script, and a skeleton to start from
  tests/        including full offline runs for Uruguay, Spain and the United States
```

Run the tests:

```bash
python3 -m pip install pytest
python3 -m pytest plugins/basket-compare/tests
```

See the report without shopping:

```bash
python3 plugins/basket-compare/skills/shop/scripts/report.py docs/demo/run.json --out /tmp/demo-report.html
```

Ideas and fixes are welcome as issues and pull requests.

## License

[MIT](LICENSE)
