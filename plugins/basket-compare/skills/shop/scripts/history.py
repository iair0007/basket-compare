#!/usr/bin/env python3
"""Purchase history for the shop skill (stdlib only). Built from real orders only, across all chains.

Store: DATA/history.json (DATA = $BASKET_COMPARE_HOME or ~/.basket-compare)
  {"items": {key: {"name", "brand", "size", "barcode", "unit", "buys": [{"date", "chain", "qty"}]}},
   "imports": {chain: "YYYY-MM-DD"}}                       # last day each chain's orders were read
key = barcode when known (same across chains), else the normalized name. One buy per (item, date, chain), so
importing the same order twice changes nothing.

Commands:
  history.py import-orders RESULTS_JSON [--months 6]   orders from fill-cart read_orders / ORDERS (one result or a list);
                                                       lines older than --months are skipped
  history.py usual [--exclude ITEMS_JSON] [--top 8] [--months 6] [--min 4]
        frequent items not in the current list: bought on at least --min different days within the last --months
        (a one-time buy, e.g. because of an offer, is ignored); ranked by recency-weighted count (half-life 60 days)
  history.py status [--days 14]                        JSON {chain: {"last_import", "stale", "since"}} for all known chains
  history.py show [--months 6]                         short summary
No personal data is stored: only product names, codes, quantities, chains and dates.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import userdata  # noqa: E402

HOME = userdata.data_dir()
PATH = os.path.join(HOME, "history.json")
TODAY = dt.date.today()
HALF_LIFE_DAYS = 60


def load():
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as f:
            h = json.load(f)
        if h.get("items") and "buys" not in next(iter(h["items"].values())):  # old format (1.4.0): start over
            h = {"items": {}, "imports": {}}
        h.setdefault("imports", {})
        return h
    return {"items": {}, "imports": {}}


def save(h):
    os.makedirs(HOME, exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def parse_date(s):
    """ISO, dd/mm/yyyy, dd.mm.yy, dd-mm-yyyy -> date or None."""
    s = str(s or "").strip()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", s)
        if not m:
            return None
        d, mo, y = map(int, m.groups())
        y += 2000 if y < 100 else 0
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def norm(name):
    s = re.sub(r"[\"'`׳״.,()\-]", " ", (name or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def barcode_of(x):
    for f in ("barcode", "product_code"):
        m = re.search(r"(?<!\d)(\d{13}|\d{12}|\d{8})(?!\d)", str(x.get(f) or ""))
        if m:
            return m.group(1)
    return ""


def key_of(x):
    b = barcode_of(x)
    return "b:" + b if b else "n:" + norm(x.get("name") or x.get("product_name"))


def read_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def months_ago(n):
    return TODAY - dt.timedelta(days=round(n * 30.44))


def cmd_import(a):
    data = read_json(a.results)
    results = data if isinstance(data, list) else [data]
    h, cutoff, report = load(), months_ago(a.months), {}
    for r in results:
        chain = r.get("chain") or "?"
        st = report.setdefault(chain, {"orders": 0, "lines": 0, "skipped_old": 0, "no_date": 0})
        if r.get("status") not in ("ok", "partial") or r.get("orders") is None:
            st["error"] = r.get("status") or "no orders"
            continue
        for o in r["orders"]:
            d = parse_date(o.get("date"))
            if d is None:
                st["no_date"] += 1
                continue
            if d < cutoff:
                st["skipped_old"] += 1
                continue
            st["orders"] += 1
            for line in o.get("lines") or []:
                k = key_of(line)
                if k in ("n:", "b:"):
                    continue
                e = h["items"].setdefault(k, {"name": "", "brand": None, "size": None, "barcode": None,
                                               "unit": "unit", "buys": []})
                e["name"] = line.get("product_name") or line.get("name") or e["name"]
                for f in ("brand", "size", "unit"):
                    if line.get(f):
                        e[f] = line[f]
                if barcode_of(line):
                    e["barcode"] = barcode_of(line)
                buy = {"date": d.isoformat(), "chain": chain, "qty": str(line.get("qty") or "1")}
                if not any(b["date"] == buy["date"] and b["chain"] == chain for b in e["buys"]):
                    e["buys"].append(buy)
                    st["lines"] += 1
        h["imports"][chain] = TODAY.isoformat()
    save(h)
    print(json.dumps({"per_chain": report, "items_known": len(h["items"])}, ensure_ascii=False, indent=1))


def recent(e, cutoff):
    return [b for b in e["buys"] if (parse_date(b["date"]) or dt.date.min) >= cutoff]


def cmd_usual(a):
    h, cutoff = load(), months_ago(a.months)
    excl_b, excl_n = set(), []
    if a.exclude:
        for x in read_json(a.exclude):
            if barcode_of(x):
                excl_b.add(barcode_of(x))
            excl_n.append(norm(x.get("name")))

    def excluded(e):
        if e.get("barcode") and e["barcode"] in excl_b:
            return True
        n = norm(e["name"])
        toks = set(n.split())
        return any(w and (w == n or (len(w) > 3 and w in n) or (len(n) > 3 and n in w)
                          or (len(w.split()) >= 2 and set(w.split()) <= toks)) for w in excl_n)

    rows = []
    for e in h["items"].values():
        buys = recent(e, cutoff)
        days = sorted({b["date"] for b in buys})
        if len(days) < a.min or excluded(e):
            continue
        score = sum(0.5 ** ((TODAY - parse_date(d)).days / HALF_LIFE_DAYS) for d in days)
        qtys = [b["qty"] for b in buys]
        rows.append((score, e, days, qtys, sorted({b["chain"] for b in buys})))
    rows.sort(key=lambda r: r[0], reverse=True)
    out = []
    for i, (score, e, days, qtys, chains) in enumerate(rows[: a.top], 1):
        out.append({"id": f"h{i}", "name": e["name"], "brand": e.get("brand"), "size": e.get("size"),
                    "barcode": e.get("barcode"), "unit": e.get("unit") or "unit",
                    "usual_qty": max(set(qtys), key=qtys.count), "times": len(days), "last": days[-1],
                    "chains": chains, "score": round(score, 2)})
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_status(a):
    h = load()
    out = {}
    for c, d in h["imports"].items():
        last = parse_date(d)
        out[c] = {"last_import": d, "stale": (TODAY - last).days >= a.days, "since": d}
    print(json.dumps(out, indent=1))


def cmd_show(a):
    h, cutoff = load(), months_ago(a.months)
    rows = [(len({b["date"] for b in recent(e, cutoff)}), e) for e in h["items"].values()]
    rows = sorted([r for r in rows if r[0]], key=lambda r: r[0], reverse=True)
    print(f"{len(rows)} products bought in the last {a.months} months; last import per chain: "
          + (", ".join(f"{c} {d}" for c, d in sorted(h["imports"].items())) or "none"))
    for n, e in rows[:15]:
        print(f"  {n:>3}x  {e['name']}")


def main():
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("import-orders"); x.add_argument("results"); x.add_argument("--months", type=float, default=6)
    x.set_defaults(f=cmd_import)
    x = s.add_parser("usual"); x.add_argument("--exclude"); x.add_argument("--top", type=int, default=8)
    x.add_argument("--months", type=float, default=6); x.add_argument("--min", type=int, default=4)
    x.set_defaults(f=cmd_usual)
    x = s.add_parser("status"); x.add_argument("--days", type=int, default=14); x.set_defaults(f=cmd_status)
    x = s.add_parser("show"); x.add_argument("--months", type=float, default=6); x.set_defaults(f=cmd_show)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    sys.exit(main())
