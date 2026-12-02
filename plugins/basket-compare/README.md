# basket-compare plugin

Install: `/plugin install basket-compare --marketplace iair0007/basket-compare`

See the [repository README](../../README.md).

Needs Python 3.9+ and Node.js LTS (18+); tested on macOS (Linux should work; Windows untested). `basket-shop doctor` checks this computer and says
what to fix.

Skills: `setup`, `add-chain`, `shop-login`, `shop` (user-facing); `fill-cart`, `review-cart`, `check-links` (used by `shop`
for stores without an adapter).

Store adapters: none ship with the plugin. Each user's are learned on their own computer for their own stores
(`~/.basket-compare/adapters/`); [`adapters/README.md`](adapters/README.md) holds the format and a generic skeleton.

Privacy: nothing of the user is in this folder. The profile (country, city, optional postal code; never a street
address), the logins and the history live in `~/.basket-compare` on the user's own computer.
