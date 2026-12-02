#!/usr/bin/env python3
"""storeapi: run a store adapter (DATA/adapters/*.js, format in PLUGIN/adapters/README.md) in a chain's own browser.

The plugin ships no adapter: each user's adapters are learned on their own machine, for their own stores.

    storeapi.py status                         which chains have an adapter (JSON)
    storeapi.py detect <chain>|--all           does an adapter the user already has (another chain on the same site
                                               platform) fit this chain? save it in DATA/adapters.json
    storeapi.py whoami <chain>                 {"state": "ok" | "logged_out" | "edit_mode" | "blocked", ...}
    storeapi.py preflight <chain>...           every chain in parallel: login state + cart summary (JSON)
    storeapi.py search <chain> QUERIES.json    [{key, q, barcode}] -> {key: [products]}  (--limit N, --out FILE)
    storeapi.py cart <chain>                   the cart as JSON (--out FILE)
    storeapi.py slots <chain> [--days N]       the delivery windows of the next N days (default 14), read-only:
                                               {"slots": [{date, from, to, free, fee}], "open", "horizon"}, or
                                               {"supported": false} when the adapter has no `slots` method yet
    storeapi.py apply <chain> OPS.json         [{op, id, ref, qty, unit, step}] -> {done, errors}
    storeapi.py selftest <chain> --query TEXT  read-only check of a new adapter: whoami, search, cart
                                               (--adapter NAME on any command: use that adapter file)
    storeapi.py probe <chain> search --query TEXT   learning a new adapter: search with the site's own box while
                                               recording its network calls; prints a short summary of them
    storeapi.py probe <chain> start|dump|stop  record while you click (e.g. add one product), then summarise
    storeapi.py fees <chain> --fee 35.90 [--free-from 750 --fee-above 0 --min-order 250]
                                               the store's delivery fee table, for carts that do not show the fee

The adapter code runs through `basket-browser <chain> run-code --filename <file>` (Playwright CLI), so it uses the
chain's own window and login. The browser is opened on the chain's home page when it is not open yet.
Stdlib only. Prints JSON; exit code 0 = ok, 1 = adapter/site error, 2 = usage error.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import userdata  # noqa: E402

PLUGIN = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BIN = os.path.join(PLUGIN, "bin", "basket-browser")
FORCE_ADAPTER = None       # --adapter NAME: test a new adapter file before detect maps it
SEARCH_CHUNK = 12          # queries per browser call (keeps each call well under the CLI timeout)


class AdapterError(Exception):
    pass


# ---------- adapters on disk ----------

def local_dir():
    return os.path.join(userdata.data_dir(), "adapters")


def adapter_names():
    names = set()
    d = local_dir()
    if os.path.isdir(d):
        names |= {f[:-3] for f in os.listdir(d) if f.endswith(".js")}
    return sorted(names)


def adapter_path(name):
    p = os.path.join(local_dir(), name + ".js")
    return p if os.path.exists(p) else None


def mapping_path():
    return os.path.join(userdata.data_dir(), "adapters.json")


def load_mapping():
    try:
        with open(mapping_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_mapping(m):
    os.makedirs(userdata.data_dir(), exist_ok=True)
    tmp = mapping_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    os.replace(tmp, mapping_path())


def chain_info(key):
    for c in userdata.load_chains():
        if c["key"] == key:
            return c
    raise AdapterError(f"unknown chain {key!r} (not in {userdata.chains_dir()})")


def adapter_for(key):
    """Adapter name for a chain: DATA/adapters.json, else a local adapter named like the chain, else None."""
    m = load_mapping().get(key) or {}
    if m.get("adapter") and adapter_path(m["adapter"]):
        return m["adapter"]
    if os.path.exists(os.path.join(local_dir(), key + ".js")):
        return key
    return None


# ---------- running code in the chain's browser ----------

WRAPPER = """async (page) => {
  const HOME = %(home)s;
  const A = (%(src)s);
  try {
    const want = new URL(HOME).hostname.replace(/^www\\./, "");
    let here = ""; try { here = new URL(page.url()).hostname.replace(/^www\\./, ""); } catch (e) {}
    if (!here || !(here === want || here.endsWith("." + want) || want.endsWith("." + here))) {
      await page.goto(HOME, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(3000);
    }
    if (A.ready) await A.ready(page);
    const r = await A[%(method)s](page, ...%(args)s);
    return JSON.stringify({ ok: true, result: r === undefined ? null : r });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String((e && e.message) || e).slice(0, 800) });
  }
}
"""


def parse_cli_output(out):
    """Playwright CLI prints '### Result' then the returned value as a JSON string, or '### Error' then text."""
    m = re.search(r"### Result\s*\n(.*?)(?:\n### |\Z)", out, re.S)
    if not m:
        e = re.search(r"### Error\s*\n(.*?)(?:\n### |\Z)", out, re.S)
        raise AdapterError((e.group(1) if e else out or "no output").strip()[:800])
    raw = m.group(1).strip()
    try:
        val = json.loads(raw)
        if isinstance(val, str):
            val = json.loads(val)
    except ValueError as ex:
        raise AdapterError(f"cannot read adapter output: {ex}: {raw[:200]}")
    if not isinstance(val, dict) or "ok" not in val:
        raise AdapterError(f"unexpected adapter output: {raw[:200]}")
    if not val["ok"]:
        raise AdapterError(val.get("error") or "adapter error")
    return val["result"]


def browser(args, timeout=600):
    p = subprocess.run([sys.executable, BIN] + args, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + (("\n" + p.stderr) if p.stderr.strip() else "")


def ensure_open(key, home):
    rc, out = browser(["list"])
    try:
        if key in json.loads(out.strip().splitlines()[0]).get("open", []):
            return
    except (ValueError, IndexError):
        pass
    rc, out = browser([key, "open", home], timeout=180)
    if rc != 0:
        raise AdapterError(f"could not open the {key} browser: {out.strip()[:300]}")


PROBE = os.path.join(HERE, "probe.js")


def area_cities():
    """The user's city as the profile has it (and as local sites spell it): adapters check the branch with it."""
    area = (userdata.load_profile() or {}).get("area") or {}
    return [c for c in (area.get("city"), area.get("city_local")) if c]


def area_opts():
    """What adapters get to find the user's branch: {"cities": [...]} plus "postal" and "country" when known.
    Never a street address (the profile holds none)."""
    area = (userdata.load_profile() or {}).get("area") or {}
    out = {"cities": area_cities()}
    if area.get("postal_code"):
        out["postal"] = str(area["postal_code"])
    if area.get("country"):
        out["country"] = area["country"]
    return out


def call(key, method, *args, adapter=None, timeout=240, src_path=None):
    info = chain_info(key)
    if method in ("whoami", "cart") and not args:
        args = (area_opts(),)    # adapters that do not use it ignore the extra argument
    path = src_path
    if not path:
        name = adapter or FORCE_ADAPTER or adapter_for(key)
        if not name:
            raise AdapterError(f"no adapter for {key}: run `storeapi.py detect {key}`")
        path = adapter_path(name)
        if not path:
            raise AdapterError(f"adapter file {name}.js not found")
    with open(path, encoding="utf-8") as f:
        src = f.read().strip().rstrip(";")
    code = WRAPPER % {"home": json.dumps(info["home"]), "src": src, "method": json.dumps(method),
                      "args": json.dumps(list(args), ensure_ascii=False)}
    ensure_open(key, info["home"])
    d = os.path.join(userdata.data_dir(), "browser-work", "calls")
    os.makedirs(d, exist_ok=True)
    fd, fn = tempfile.mkstemp(prefix=f"{key}-{method}-", suffix=".js", dir=d)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(code)
    try:
        rc, out = browser([key, "run-code", "--filename", fn], timeout=timeout)
        return parse_cli_output(out)
    finally:
        try:
            os.remove(fn)
        except OSError:
            pass


# ---------- higher-level operations ----------

def search(key, queries, limit=8):
    out = {}
    for i in range(0, len(queries), SEARCH_CHUNK):
        out.update(call(key, "search", queries[i:i + SEARCH_CHUNK], {"limit": limit}) or {})
    return out


def adapter_has(name, method):
    """Does the adapter file define this method (a cheap text check, no browser)?"""
    path = adapter_path(name) if name else None
    try:
        with open(path, encoding="utf-8") as f:
            return bool(re.search(r"\b(?:async\s+)?%s\s*\(" % re.escape(method), f.read()))
    except (OSError, TypeError):
        return False


def slots(key, days=14):
    """Delivery windows from the adapter's read-only `slots` method. {"supported": False} when it has none."""
    name = adapter_for(key)
    if not name:
        raise AdapterError(f"no adapter for {key}: run `storeapi.py detect {key}`")
    if not adapter_has(name, "slots"):
        return {"supported": False}
    today = datetime.date.today()
    opts = dict(area_opts(), **{"from": today.isoformat(), "days": int(days)})
    try:
        out = call(key, "slots", opts)
    except AdapterError as e:
        if "not a function" in str(e):
            return {"supported": False}
        raise
    out = out if isinstance(out, dict) else {"slots": out or []}
    out["supported"] = True
    out["slots"] = [s for s in out.get("slots") or [] if isinstance(s, dict) and s.get("date")]
    return out


def preflight_one(key):
    res = {"chain": key, "adapter": adapter_for(key)}
    res["slots_reader"] = adapter_has(res["adapter"], "slots")
    if not res["adapter"]:
        res["state"] = "no_adapter"
        return res
    try:
        who = call(key, "whoami") or {}
        if who.get("state") == "wrong_branch":
            # the profile knows the user's city: move the window to the branch that delivers there (as the site's own
            # "choose your area" does), then check again
            try:
                moved = call(key, "set_branch", area_opts()) or {}
            except AdapterError as e:
                moved = {"changed": False, "note": str(e)[:200]}
            if moved.get("changed"):
                res["branch_changed"] = {k: moved.get(k) for k in ("from", "to", "area")}
                who = call(key, "whoami") or {}
        res.update(state=who.get("state"), note=who.get("note"))
        if who.get("state") == "ok":
            c = call(key, "cart") or {}
            res["cart"] = {"lines": len(c.get("lines") or []), "items_total": c.get("items_total"),
                           "delivery_fee": c.get("delivery_fee"), "discounts": c.get("discounts") or []}
    except (AdapterError, subprocess.TimeoutExpired) as e:
        res.update(state="error", note=str(e)[:300])
    return res


def preflight(keys):
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(keys))) as ex:
        return list(ex.map(preflight_one, keys))


def detect(key):
    info = chain_info(key)
    ensure_open(key, info["home"])
    for name in adapter_names():
        try:
            if call(key, "detect", adapter=name, timeout=120):
                m = load_mapping()
                # keep what else is known about the store (its delivery fee table)
                m[key] = dict(m.get(key) or {}, adapter=name, checked=datetime.date.today().isoformat())
                save_mapping(m)
                return name
        except (AdapterError, subprocess.TimeoutExpired):
            continue
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int, default=8)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--out")
    ap.add_argument("--query")
    ap.add_argument("--adapter", help="use this adapter (DATA/adapters/<name>.js) instead of the mapped one")
    ap.add_argument("--fee")
    ap.add_argument("--free-from")
    ap.add_argument("--fee-above")
    ap.add_argument("--min-order")
    a = ap.parse_args(argv)
    global FORCE_ADAPTER
    FORCE_ADAPTER = a.adapter

    def emit(obj):
        txt = json.dumps(obj, ensure_ascii=False, indent=1)
        if a.out:
            os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(txt)
            print(json.dumps({"written": a.out}))
        else:
            print(txt)

    try:
        if a.cmd == "status":
            m = load_mapping()
            emit({c["key"]: (adapter_for(c["key"]) or None) for c in userdata.load_chains()} | {"_adapters": adapter_names(),
                  "_checked": {k: v.get("checked") for k, v in m.items()}})
        elif a.cmd == "detect":
            keys = [c["key"] for c in userdata.load_chains()] if a.all else a.args
            if not keys:
                ap.error("detect needs a chain or --all")
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(keys)) as ex:
                emit(dict(zip(keys, ex.map(detect, keys))))
        elif a.cmd == "preflight":
            keys = [k for x in a.args for k in x.split(",") if k] or [c["key"] for c in userdata.load_chains()]
            emit(preflight(keys))
        elif a.cmd in ("whoami", "cart"):
            emit(call(a.args[0], a.cmd))
        elif a.cmd == "slots":
            emit(slots(a.args[0], a.days))
        elif a.cmd == "search":
            with open(a.args[1], encoding="utf-8") as f:
                emit(search(a.args[0], json.load(f), a.limit))
        elif a.cmd == "apply":
            with open(a.args[1], encoding="utf-8") as f:
                emit(call(a.args[0], "apply", json.load(f)))
        elif a.cmd == "probe":
            key, action = a.args[0], (a.args[1] if len(a.args) > 1 else "dump")
            if action not in ("start", "stop", "dump", "search"):
                ap.error("probe action: start, stop, dump or search")
            if action == "search" and not a.query:
                ap.error("probe search needs --query")
            args = [a.query] if action == "search" else ([{"query": a.query}] if action == "dump" else [])
            emit(call(key, action, *args, src_path=PROBE, timeout=180))
        elif a.cmd == "fees":
            m = load_mapping()
            e = m.setdefault(a.args[0], {})
            # change only the values given: "--fee 30" must not drop the store's free_from / fee_above rule.
            # An empty value ("--fee-above ''") removes that one rule.
            fees = dict(e.get("fees") or {})
            for k, v in (("fee", a.fee), ("free_from", a.free_from), ("fee_above", a.fee_above),
                         ("min_order", a.min_order)):
                if v == "":
                    fees.pop(k, None)
                elif v is not None:
                    fees[k] = v
            e["fees"] = fees
            save_mapping(m)
            emit({a.args[0]: e})
        elif a.cmd == "selftest":
            key = a.args[0]
            out = {"whoami": call(key, "whoami")}
            q = a.query or "milk"
            res = search(key, [{"key": "q", "q": q}], 5).get("q") or []
            out["search"] = {"query": q, "found": len(res), "first": res[:2]}
            c = call(key, "cart") or {}
            out["cart"] = {"lines": len(c.get("lines") or []), "first": (c.get("lines") or [])[:2],
                           **{k: c.get(k) for k in ("items_total", "delivery_fee", "cart_total_site", "min_order")}}
            need = {"id", "name", "price", "sold_by", "url"}
            out["problems"] = ([f"search result misses {sorted(need - set(res[0]))}"] if res and need - set(res[0]) else []) + \
                              ([] if res else [f"search for {q!r} found nothing"])
            emit(out)
            return 0 if not out["problems"] else 1
        else:
            ap.error(f"unknown command {a.cmd}")
    except (AdapterError, subprocess.TimeoutExpired, OSError, ValueError, IndexError) as e:
        print(json.dumps({"error": str(e)[:800]}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
