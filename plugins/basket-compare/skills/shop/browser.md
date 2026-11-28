# Driving a chain's browser

Every chain has its own real browser window with its own saved profile (`DATA/browser/<key>/`, where the login is
kept). You drive it from the Bash tool with `basket-browser`, a command this plugin puts on PATH (if the shell says
"command not found", use the full path `PLUGIN/bin/basket-browser`). It wraps Microsoft's Playwright CLI.

```bash
basket-browser <key> open <url>        # opens the chain's window (or goes to url if it is already open)
basket-browser <key> snapshot          # the page as a tree with element refs (e12, f1e7, ...)
basket-browser <key> find "Add to cart"  # search the snapshot for text; returns matching nodes with refs
basket-browser <key> click e12
basket-browser <key> fill e5 "oat milk" --submit   # type into a field, Enter
basket-browser <key> type "oat milk"   # type into the focused field
basket-browser <key> press Enter
basket-browser <key> select e9 "2"
basket-browser <key> goto <url>
basket-browser <key> go-back
basket-browser <key> eval "() => document.title"   # run JavaScript on the page; prints the result
basket-browser <key> eval "el => el.src" e31       # ... on one element
basket-browser <key> tab-list                      # tab-new <url>, tab-select <i>, tab-close <i>
basket-browser <key> dialog-dismiss
basket-browser list                    # which chain windows are open
```

- Use **only your own chain's key**. Another key is another agent's (or the user's) window.
- Always start with `open`. Refs come from the last snapshot or action output: after a page changes, use the refs
  from that output (or a new `snapshot`), never old ones.
- A command that changes the page prints the new page state. Big pages print a link to a snapshot file instead
  (`[Snapshot](/…/page-….yml)`): read that file, or use `find "<text>"` to get only the part you need.
- Prefer `find` and `eval` over full snapshots on long product lists; they cost far fewer tokens.
- Commands run one at a time per chain; never run two commands for the same key in parallel.
- Leave the window open when you finish (the user checks out there). Only the user closes it.
- Blocked: `delete-data`, `kill-all`, `close-all` per chain, `attach`, `install`.
- `run-code` is how `skills/shop/scripts/storeapi.py` runs a store adapter (`PLUGIN/adapters/`) in this window. Use
  `storeapi.py` for that, and never run it while another agent drives the same chain.
- `npx not found`: stop with status `error`, message "Node.js is not installed".
