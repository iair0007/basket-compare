---
name: shop-login
description: Open the supermarket browsers (all registered chains, or only the ones the user names) on their login pages so the user can log in once; the logins are kept in per-chain browser profiles that the /shop workflow reuses. Use when the user says /shop-login, "log me in to the supermarkets", or when /shop reported needs_login.
---

# Log in to the supermarket sites (interactive, main session)

`PLUGIN` = this plugin's folder (two levels above this file). `UD` = `python3 PLUGIN/skills/shop/scripts/userdata.py`.
No profile (`UD show` exits 1): run the `setup` skill first. Talk in the profile's `language`.

Each chain has its own real browser window with a saved profile in `DATA/browser/<key>/`, driven with
`basket-browser <key> ...` (read `PLUGIN/skills/shop/browser.md`). A login done here is reused by `/shop` until the
site logs the user out.

If the user names some chains (`@tesco`, any name or alias), do only those; otherwise all in `UD chains`.

1. For each chain: `basket-browser <key> open <login or home>` (one Bash call per chain; they may run in parallel),
   then `basket-browser <key> find` for the site's sign-in / account words, or a snapshot.
   Decide from the page whether the user is already logged in (account name / "my account" in the site's language
   visible, no "sign in"). Write the marker you used under "Learned notes" in `DATA/chains/<key>.md` if missing.
2. Tell the user, in one short list, which are already logged in and which are not. For the ones that are not,
   say: "a browser window for <chain> is open - log in there (and pass any browser check), then tell me".
   **Never type the password, one-time code or ID yourself, and never ask the user to send them in chat.**
   You may click the site's "sign in" button to open the login form for them.
   No account at a chain: the user can create one themself in that same window (you may open the site's "sign up" /
   "register" page, but never fill or submit it), or leave the chain out (`@` the others in `/shop`, or remove it with
   add-chain). Carts, saved address, club prices and coupons live in the account, so a chain is only shopped logged in.
3. When the user says done, snapshot each again and confirm. If the logged-in site shows that it does not deliver
   to the user's saved address, note `delivers: no` in `DATA/chains/<key>.md` and suggest removing that chain with
   add-chain. Report the final state per chain.
4. Do not open the cart, add products, or change any account setting. Leave the windows open; the user may close
   them (the login stays saved in the profile either way).
