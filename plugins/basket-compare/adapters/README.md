# Store adapters

An adapter is a small JavaScript file that lets the plugin **search, read the cart and change the cart of one online
supermarket with code instead of clicks**. It runs inside the store's own logged-in browser window (the same window
the user logged in to), so it uses the site's own session, cookies and bot checks, and calls the site's own JSON
endpoints or app state.

With an adapter, a `/shop` run needs no browsing agent for that store: searching 40 items and filling the cart takes
a few calls and seconds, and Claude only decides *which* product to pick. Without one, a browsing agent fills the
cart and then writes an adapter for the next run (`skills/fill-cart`, step 8).

**The plugin ships no adapter.** This folder holds only this description. Every user's adapters are written on their
own computer, for the stores they registered, the first time a run meets a store (`skills/fill-cart`, "How to learn an
adapter"), and improved there when a site changes. Nothing about any store or any user is built into the plugin.

Where they live (`DATA` = `~/.basket-compare`, or `$BASKET_COMPARE_HOME`):
- `DATA/adapters/<name>.js`: the user's adapters. One file can serve several of the user's chains when their sites run
  on the same shop platform (`basket-shop store detect <chain>` tries the user's existing adapters on a new chain).
- `DATA/adapters.json`: `{chain_key: {"adapter": "<name>", "checked": "YYYY-MM-DD", "fees": {...}}}`, written by
  `basket-shop store detect` and `basket-shop store fees`.

## Format

The file is one JavaScript **expression** that evaluates to an object (no `module.exports`, no imports). Every method
is `async` and gets Playwright's `page` as its first argument. Use `page.evaluate(...)` to run code in the store page
(`fetch` with the page's cookies, the app's state); use `page.goto` only when the site has no JSON way.

```js
({
  name: "myplatform",
  version: 1,
  // true when the open page is a store this adapter can drive (cheap check, no network call if possible)
  async detect(page) { return await page.evaluate(() => !!window.SomeAppGlobal); },
  async whoami(page) { /* -> Who */ },
  async search(page, queries, opts) { /* queries: [{key, q, barcode}] -> {key: [Product]} */ },
  async cart(page) { /* -> Cart */ },
  async apply(page, ops) { /* ops: [{op: "add"|"set"|"remove", id, ref, qty, unit}] -> {done: [...], errors: [...]} */ },
  async slots(page, opts) { /* optional: delivery windows, read-only -> Slots (see below) */ },
})
```

### Who
`{"state": "ok" | "logged_out" | "edit_mode" | "blocked", "note": "short text or null"}`.
`edit_mode` = the account is editing an earlier order (adding would change that order). Never return the account
holder's name, email, phone or address.

### Product (search results)
```json
{"id": "site product id (string)", "ref": "anything apply() needs to add it, or null",
 "name": "as on the site", "brand": "or null", "barcode": "EAN/UPC 8-14 digits or null (never guess)",
 "size": "500 g / 1.5 l / 6 x 100 g, as shown, or null", "net_kg": "pack net weight in kg (or l), or null",
 "sold_by": "unit | kg", "step": "kg step for sold_by kg (e.g. 0.5), else null",
 "price": "price per unit, or per kg when sold_by is kg (number)", "promo_text": "promotion as shown, or null",
 "promo_until": "YYYY-MM-DD or null", "in_stock": true, "url": "product page (absolute)", "image_url": "absolute or null"}
```
**Weighed goods, check before shipping an adapter:** `price` is per kg only with `sold_by: "kg"`; a pack sold by
weight (a 3.8 kg potato bag) is `sold_by: "unit"` with the price of the whole pack. A "weight" field on loose produce is
often the average weight of one piece, not a pack: on one platform it made a 7.90/kg cucumber look like 0.79. In
`cart`, `unit_price x qty` must explain `line_total`; the report refuses to build when it cannot.

**Stock and fees:** a line kept in the cart for an out-of-stock product is `out_of_stock: true`. A delivery fee the
cart shows as 0 only because no delivery time is chosen is `null` (add `delivery_fee_options`: the prices of the
store's delivery areas, when the site lists them). A pack priced by weight whose weight is not printed has
`price_per_kg` (and `price` per kg as well); the runner works out the pack price from the cart.

**Branch:** search, prices and stock must come from the account's own branch / delivery area. A site's "current store"
getter can answer with a default branch while no address is chosen: say so in the `whoami` note.
`whoami`, `cart` and `set_branch` get `{cities: [...], postal, country}` (the profile's city and `city_local` as the
sites spell it; `postal` and `country` only when the profile has them - many UK, EU and US sites pick the branch from
the postal code, so prefer it there): when the
window's branch does not deliver there but another branch does, `whoami` answers `state: "wrong_branch"`. A pickup
price is never a delivery fee.

Return at most `opts.limit` (default 8) products per query, best match first. A barcode query
(`barcode` set) should return only products with that barcode when the site can tell.

### Cart
```json
{"lines": [{"id", "ref", "name", "barcode", "qty": "number as string", "unit": "unit | kg", "unit_price", "line_total",
            "promo_text", "url", "image_url"}],
 "items_total": "sum the site shows for the products (after product promotions, before coupons)",
 "cart_total_site": "what the site asks to pay, or null", "delivery_fee": "or null", "min_order": "or null",
 "free_delivery_from": "or null", "discounts": [{"text", "amount"}], "cart_url": "page where the user checks out"}
```
Money as numbers, or strings exactly as the site shows them **with the currency sign** ("$ 1.250", "12,90 €",
"$1,234.56"): the scripts read both decimal styles, and the sign tells them that "1.250" is twelve hundred fifty
where dots group thousands. The scripts do the arithmetic with Decimal.
Weights are kg: a site that prices loose goods per pound (US) gives `price` per kg (per lb ÷ 0.45359237) and
`sold_by: "kg"` with the step converted too; sizes stay as shown ("1 lb", "12 oz" are read). Where shelf prices
exclude sales tax, give the prices without tax and say so in the `cart` note: every store is then compared the same way.
A delivery fee, deposit or coupon that the site shows as a cart line is not a product line: leave it out of `lines`
and report it in `delivery_fee` / `discounts`. Fields the site does not show (`min_order`, `free_delivery_from`) stay
null; the user's fee table (`basket-shop store fees`) fills them in.

### slots (optional, read-only)
`slots(page, {from: "YYYY-MM-DD", days, cities, postal, country})` returns the delivery windows the site offers for the
next `days` days, so a run can tell whether a store delivers on the asked day (today and tomorrow included):
```json
{"slots": [{"date": "YYYY-MM-DD", "from": "08:00", "to": "10:00", "free": true, "fee": 9.9}],
 "open": true, "horizon": "YYYY-MM-DD or null (last day the site opens yet)", "cutoff": "order by 11:00, or null"}
```
`free` is false for a full window (greyed out), `fee` is that window's own delivery price when the site shows one.
Most sites list their windows through a JSON call the delivery-time picker makes (GET, or a POST that only *asks*);
call that. **Read only: never select, reserve or confirm a window, never change the address** - many sites hold a
window the moment it is chosen. When the picker can only be reached by starting checkout, leave `slots` out; the run
then says the windows could not be read.

### apply
Runs the ops in order and **waits until the site saved them** (server answered / app finished syncing).
When the cart lives in the page's app state (Vuex, Redux, an Angular service) and the server only prices the whole
cart, call the app's own actions / mutations (what its + and − buttons do) and wait for the app to finish re-pricing.
`add` = put `qty` of product `id` in the cart (if it is already there, set it to `qty`), `set` = set the cart line of
`id` to `qty`, `remove` = take the line out. `qty` is units, or kg for `unit: "kg"`. Never touch lines not named in
`ops`. Return `{"done": [ids], "errors": [{"id", "error"}]}`; the runner reads the cart back afterwards to verify.

## Rules for adapter code
- Never check out, pay, choose a delivery slot, enter or read payment data, or change addresses.
- Never send personal data anywhere; only the store's own origin / API.
- Space requests (`await new Promise(r => setTimeout(r, ms))`) when the site rate-limits; on HTTP 429 or a
  Cloudflare 1015 page, wait and retry a few times instead of failing.
- Keep results small: return only the fields above.
- Test with `basket-shop store selftest <chain> --query "<common product>"`
  (read-only: whoami, search, cart).

## A skeleton to start from
A generic shape for the common case (a site whose page calls a JSON API with its own cookies or a token it keeps in
`localStorage`). Every path, field and name below is a placeholder: replace each with what the probe showed for this
site, and never write the user's city, branch, account id or token into the file; read them at run time.

```js
({
  name: "<chain key or platform name>",
  version: 1,
  async detect(page) { return await page.evaluate(() => /<site host>$/.test(location.hostname)); },
  async whoami(page, opts) {
    return await page.evaluate(async () => {
      const r = await fetch("/<account endpoint>", { credentials: "include" });
      if (r.status === 401 || r.status === 403) return { state: "logged_out", note: null };
      return { state: "ok", note: null };
    });
  },
  async search(page, queries, opts) {
    return await page.evaluate(async ({ queries, limit }) => {
      const out = {};
      for (const q of queries) {
        const r = await fetch("/<search endpoint>?q=" + encodeURIComponent(q.barcode || q.q), { credentials: "include" });
        const items = ((await r.json()).<results path>) || [];
        out[q.key] = items.slice(0, limit).map(p => ({
          id: String(p.<id>), ref: null, name: p.<name>, brand: p.<brand> || null, barcode: p.<ean> || null,
          size: p.<size> || null, net_kg: null, sold_by: p.<by weight> ? "kg" : "unit", step: null,
          price: Number(p.<price>), promo_text: p.<promo> || null, promo_until: null, in_stock: p.<in stock> !== false,
          url: new URL(p.<url>, location.origin).href, image_url: p.<image> || null }));
        await new Promise(r => setTimeout(r, 300));
      }
      return out;
    }, { queries, limit: (opts && opts.limit) || 8 });
  },
  async cart(page, opts) { /* GET the cart endpoint -> {lines, items_total, delivery_fee, ...} (see Cart) */ },
  async apply(page, ops) { /* one POST / PUT per op, as the site's own buttons do -> {done, errors} */ },
})
```

## Writing one
`basket-shop store probe <chain> search --query "<common product>"` searches with the site's own search box while
recording the site's network calls, and prints which calls returned products (with the fields of the first one),
which framework the page uses and where its state lives. `probe <chain> start`, then one add / change / remove with
the site's buttons, then `probe <chain> dump` shows the cart calls. Personal values are redacted in the summary.
The full procedure is in `skills/fill-cart/SKILL.md` ("How to learn an adapter").
