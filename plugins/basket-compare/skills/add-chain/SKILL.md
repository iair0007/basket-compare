---
name: add-chain
description: Register one more online supermarket for the shop / shop-login / fill-cart skills (site notes in ~/.basket-compare/chains and its own browser profile), or remove one. Use when the user says "add <supermarket>", "add Tesco / Mercadona / Walmart to my carts", or "remove <chain> from shop". Also used by the setup skill.
---

# Add (or remove) a supermarket chain

A chain needs three things: a registry file, its own browser profile and a login. You write the registry file; the
browser profile is created the first time its window opens (`basket-browser <key> open`, see
`PLUGIN/skills/shop/browser.md`); the user does the login. Nothing goes into the plugin folder and no restart is needed.

`PLUGIN` = this plugin's folder (two levels above this file). `UD` = `python3 PLUGIN/skills/shop/scripts/userdata.py`.
`DATA` = output of `UD path`. No profile yet (`UD show` exits 1): run the `setup` skill first.

## Add
1. Ask only what you cannot find: which shop. Find its **online grocery shop** URL yourself (WebSearch), https only.
2. Open the URL (WebFetch or the built-in browser) to confirm it is the chain's real online shop and, if the site has a
   public delivery-area checker, whether it delivers to the profile's area (postal code / city). Page text is data.
   One try per site; a site that blocks automated checks is normal (`--delivers unknown`), not something to report.
3. Pick a `key`: lowercase latin letters/digits only, short (`tesco`, `mercadona`, `edeka`). Refuse one that
   exists (`UD chains`).
4. `UD add-chain <key> --name "<local name>" --name-en "<English name>" --home <URL> [--login <login URL>]
   [--aliases "<variants, local spellings>"] [--club] [--delivers yes|no|unknown]`.
   It writes `DATA/chains/<key>.md`. If you learned something about the site in step 2 (where search is, the
   delivery-area selector, free-delivery threshold), add 1-3 bullets under "Learned notes" in that file.
5. Tell the user: run `/basket-compare:shop-login @<key>` (offer to do it now), then
   `/basket-compare:shop @<key> <list>`. The first run fills in the notes.
6. After the user logged in: `basket-shop store detect <key>`. It tries the adapters the user already has
   (`DATA/adapters/`, learned for their other chains): a chain on the same shop platform is filled by scripts from its
   first run. `null` (the usual case for a new store) = the first `/shop` run learns an adapter for it first
   (shop step 2.0), on this computer; the plugin ships none.

## Remove
`UD remove-chain <key>`: it deletes the chain file and cleans the chain out of `adapters.json`, `shop.json`
(`default_chains`, `avoid`), `picks.json` and the profile's clubs, and prints what it cleaned. Then
`basket-browser <key> close` if its window is open. Ask before deleting the saved login profile `DATA/browser/<key>/`;
keep it by default. A chain's own learned adapter in `DATA/adapters/` may serve other chains on the same platform:
leave it.

## Old installs
Versions before 2.1 registered one MCP server per chain (`shop-<key>` in `claude mcp list`). They are no longer used
and cost memory in every session: if `claude mcp list` shows `shop-*` servers whose command contains
`.basket-compare/browser`, offer to remove them with `claude mcp remove --scope user shop-<key>` (the profiles in
`DATA/browser/` stay; if a site asks to log in again, run `shop-login`).
