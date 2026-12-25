#!/usr/bin/env python3
"""Render the /shop comparison as one HTML page (stdlib only, Decimal money).

Usage: report.py RUN_JSON [--out PATH]
       report.py --strings LANG                 labels still missing in DATA/i18n/LANG.json (JSON, English values)
       report.py --save-strings LANG FILE       check + merge translations into DATA/i18n/LANG.json
RUN_JSON:
  {"date": "2026-11-22",
   "delivery": {"date": "2026-11-26" or null, "window": "any|morning|afternoon|evening|HH:MM-HH:MM"},  # optional
   "items": [...normalized list items...],
   "chains": {"carrefour": {"name": "...", "name_en": "..."}, ...},       # optional, for labels
   "currency_symbol": "€", "language": "es",                              # from the profile
   "results": [...fill-cart results...],
   "source_chain": "carrefour" or null,                                    # cart copied from this chain
   "usual": [...history.py usual output...],                               # optional
   }
Writes the page (default DATA/reports/shop-<date>-<HHMM>.html) and prints a JSON summary.
All figures come from the carts; nothing is ordered or paid.
"""
import argparse
import datetime as dt
import html
import itertools
import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cartcheck
import runlock  # noqa: E402
import userdata  # noqa: E402

OK = ("ok", "partial")


def money(s):
    if s is None:
        return None
    if isinstance(s, (int, float, Decimal)):
        return Decimal(str(s))
    t = re.sub(r"[^\d.,\-]", "", str(s))
    if not t:
        return None
    if "," in t and "." not in t and re.search(r",\d{1,2}$", t):
        t = t.replace(",", ".")
    t = t.replace(",", "")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


SYMBOL = "¤"  # set from run.json "currency_symbol" (the user's profile) in main()
# Currencies whose prices are shown without cents (ISO 4217 minor unit 0, or no coins in use)
NO_CENTS = {"JPY", "KRW", "VND", "CLP", "ISK", "PYG", "UGX", "XAF", "XOF", "IDR", "COP", "HUF", "TWD", "KZT", "IQD"}
CENTS = Decimal("0.01")  # set in main() from the currency code

# ---- language -------------------------------------------------------------------------------------------------
# Every label is written in English inside T("..."). A translation file DATA/i18n/<lang>.json maps the English
# template to the user's language (written once by the shop skill: `report.py --strings` lists what is missing,
# `report.py --save-strings <lang> FILE` checks and saves). A translation must keep the same {placeholders} and the
# same HTML tags (character for character), else the English one is used.
RTL = {"ar", "ckb", "dv", "fa", "he", "ks", "ku", "ps", "sd", "ug", "ur", "yi"}
LANG = "en"
TR = {}
SPECIAL = {"_money": "{symbol}{amount}", "_decimal": ".", "_thousands": ",", "_date": "{weekday} {day}/{month}"}
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
REASONS = ["out of stock", "dietary not available", "substitution not allowed"]  # fill-cart "missing" reasons
PH = re.compile(r"\{(\w+)\}")
TAG = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?>")


def T(s, **kw):
    """Label in the user's language; kw values are already HTML (escaped by the caller)."""
    t = TR.get(s) or s
    if not kw:
        return t
    try:
        return t.format(**kw)
    except (KeyError, IndexError, ValueError):
        return s.format(**kw)


def valid_translation(en, tr):
    if en in ("_decimal", "_thousands"):
        return tr in (".", ",", "'", "’", "٫", "٬", " ", "\u00a0", "\u202f")
    if not isinstance(tr, str) or not tr.strip() or len(tr) > 4 * len(SPECIAL.get(en, en)) + 40:
        return False
    src = SPECIAL.get(en, en)
    if sorted(set(PH.findall(src))) != sorted(set(PH.findall(tr))):
        return False
    if sorted(m.group(0) for m in TAG.finditer(src)) != sorted(m.group(0) for m in TAG.finditer(tr)):
        return False
    rest = TAG.sub("", PH.sub("", tr))
    return not re.search(r"[<>{}]", rest)


def i18n_path(lang):
    return os.path.join(userdata.data_dir(), "i18n", f"{lang}.json")


MONTH_FIRST = {"US", "PH", "FM", "MH", "PW", "BZ"}   # countries that write dates month/day


def load_language(lang, country=None):
    global LANG, TR
    LANG, TR = (lang or "en").lower(), {}
    cartcheck.T = T  # review texts too
    if LANG != "en":
        try:
            with open(i18n_path(LANG), encoding="utf-8") as f:
                raw = json.load(f)
            TR = {k: v for k, v in raw.items() if isinstance(k, str) and valid_translation(k, v)}
        except (OSError, ValueError):
            TR = {}
    if str(country or "").upper() in MONTH_FIRST:
        tpl = TR.get("_date") or SPECIAL["_date"]
        if tpl.find("{day}") < tpl.find("{month}"):
            TR["_date"] = tpl.replace("{day}", "\0").replace("{month}", "{day}").replace("\0", "{month}")


def all_strings():
    """Every English label: T("literal") calls in this file, categories, weekdays and the number/date formats."""
    import ast
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cartcheck.py"), encoding="utf-8") as f:
        trees = [tree, ast.parse(f.read())]
    keys = []
    for n in (x for t in trees for x in ast.walk(t)):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "T" and n.args
                and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
            keys.append(n.args[0].value)
    keys += list(CATS.values()) + WEEKDAYS + ["morning", "afternoon", "evening"] + REASONS
    out = {k: v for k, v in SPECIAL.items()}
    out.update({k: k for k in dict.fromkeys(keys) if not k.startswith("_")})
    return out


def missing_strings(lang):
    load_language(lang)
    return {k: v for k, v in all_strings().items() if k not in TR}


def save_strings(lang, path):
    lang = lang.lower()
    if not re.match(r"^[a-z]{2,3}(-[a-z0-9]{2,8})?$", lang):
        return {"error": f"bad language code {lang!r}"}
    with open(path, encoding="utf-8") as f:
        new = json.load(f)
    known = all_strings()
    load_language(lang)
    keep, rejected = dict(TR), []
    for k, v in (new.items() if isinstance(new, dict) else []):
        if k in known and valid_translation(k, v):
            keep[k] = v
        else:
            rejected.append(k)
    os.makedirs(os.path.dirname(i18n_path(lang)), exist_ok=True)
    with open(i18n_path(lang), "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, indent=1, sort_keys=True)
    return {"file": i18n_path(lang), "saved": len(keep), "missing": len([k for k in known if k not in keep]),
            "rejected": rejected}


def fmt(d):
    if d is None:
        return "—"
    n = f"{d.quantize(CENTS):,}"
    dec, th = TR.get("_decimal") or ".", TR.get("_thousands") or ","
    n = n.replace(",", "\0").replace(".", dec).replace("\0", th)
    return T("_money", symbol=esc(SYMBOL), amount=n) if "_money" in TR else f"{esc(SYMBOL)}{n}"


def esc(s):
    return html.escape(str(s if s is not None else ""))


def link(url, text):
    """Product link (http/https only), else plain text."""
    u = str(url or "")
    return (f"<a href='{esc(u)}' target='_blank' rel='noopener' dir='auto'>{esc(text)}</a>"
            if re.match(r"https?://", u) else f"<span dir='auto'>{esc(text)}</span>")


def thumb(url):
    """Small product picture (http/https only), else nothing."""
    u = str(url or "")
    return (f"<img class='th' loading='lazy' referrerpolicy='no-referrer' src='{esc(u)}' alt=''>"
            if re.match(r"https?://", u) else "")


def hm(t):
    """'8:00' / '08:00' / '8' -> '08:00' (string compare works), else None."""
    m = re.search(r"(\d{1,2})(?::(\d{2}))?", str(t or ""))
    return f"{int(m.group(1)):02d}:{m.group(2) or '00'}" if m else None


def in_window(slot, window):
    a, b = hm(slot.get("from")), hm(slot.get("to")) or hm(slot.get("from"))
    if not window or window == "any" or not a:  # unknown hours are not excluded
        return True
    if window == "morning":
        return a < "12:00"
    if window == "afternoon":
        return "12:00" <= a < "17:00"
    if window == "evening":
        return a >= "17:00" or (b or "") > "17:00"
    m = re.match(r"\s*(\d{1,2}(?::\d{2})?)\s*-\s*(\d{1,2}(?::\d{2})?)", window)
    if not m:
        return True
    lo, hi = hm(m.group(1)), hm(m.group(2))
    return a < hi and (b or a) > lo


def day(d):
    try:
        x = dt.date.fromisoformat(str(d))
        tpl = TR.get("_date") or SPECIAL["_date"]
        return tpl.format(weekday=T(WEEKDAYS[x.weekday()]), day=x.day, month=x.month)
    except ValueError:
        return str(d or "")


def delivery_of(r, want):
    """{'can': True/False/None, 'free': [...], 'text': str} for one chain result; want = run['delivery']."""
    dl = r.get("delivery") if isinstance(r.get("delivery"), dict) else {}
    date, window = (want or {}).get("date"), (want or {}).get("window") or "any"
    span = lambda s: f"{hm(s.get('from')) or '?'}–{hm(s.get('to')) or '?'}"
    alts = ", ".join(f"{day(a.get('date'))} {span(a)}" for a in (dl.get("alternatives") or [])[:3])
    if not date:
        e = dl.get("earliest")
        return {"can": None, "free": [], "text": T("earliest delivery {when}", when=f"{day(e.get('date'))} {span(e)}")
                if e else ""}
    if dl.get("slots_open") is False:
        return {"can": None, "free": [], "text": T("{day}: slots not open yet", day=day(date))}
    if not dl.get("slots_seen"):
        return {"can": None, "free": [], "text": T("{day}: delivery times not read", day=day(date))}
    free = [s for s in dl.get("slots") or [] if s.get("free") is not False and in_window(s, window)]
    if not free:
        return {"can": False, "free": [], "text": T("no delivery {day}", day=day(date))
                + (" · " + T("next: {times}", times=alts) if alts else "")}
    fees = [money(s.get("fee")) for s in free if money(s.get("fee")) is not None]
    fee = " · " + T("from {amount}", amount=fmt(min(fees))) if fees else ""
    span_all = f"{hm(free[0].get('from'))}–{hm(free[-1].get('to'))}"
    return {"can": True, "free": free,
            "text": (T("{day}: {n} windows {times}", day=day(date), n=len(free), times=span_all) if len(free) > 1
                     else T("{day}: 1 window {times}", day=day(date), times=span_all)) + fee}


def fee_at(r, s):
    """Order fees at chain result r for a product subtotal s; None = unknown (a missing fee is never zero)."""
    base, cur, free = money(r.get("delivery_fee_base")), money(r.get("delivery_fee")), money(r.get("free_delivery_from"))
    if free is not None:
        if s >= free:
            return Decimal(0)
        return base if base is not None else (cur if cur else None)  # cart was over the threshold: base fee unknown
    if cur == 0 and base:
        # the whole cart got free delivery, threshold unknown: free for an order about that size, else the base fee
        site = money(r.get("cart_total_site")) or money(r.get("cart_lines_sum"))
        return Decimal(0) if site is not None and s >= site * Decimal("0.95") else base
    return base if base is not None else cur


def coupon_at(coupons, chain, s):
    """Best single coupon (never stacked) the user has at this chain for subtotal s -> (amount, text)."""
    best = (Decimal(0), None)
    for cp in coupons:
        if cp.get("chain") != chain or s < (money(cp.get("min_spend")) or 0):
            continue
        v = money(cp.get("amount"))
        if v is None and money(cp.get("percent")):
            v = (s * money(cp["percent"]) / 100).quantize(Decimal("0.01"))
            if money(cp.get("max")) is not None:
                v = min(v, money(cp["max"]))
        if v and min(v, s) > best[0]:
            best = (min(v, s), cp.get("text") or T("coupon {amount}", amount=v))
    return best


def _median(v):
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def estimate_missing(chains, cost, item_ids):
    """Price of each item at the chains that do not have it, so every store is ranked on the whole list instead of
    only on what all of them stock. Estimate = the other stores' price for that item, each divided by that store's
    price level, times this store's level. A store's level is the median ratio of its prices to the all-store median
    on the items at least two stores sell (1 when fewer than 3 are shared). Returns {chain: {item_id: Decimal}}; an item no store has
    gets none. Estimates are only ever shown as estimates ("~") and never used to split an order."""
    pos = lambda c, i: i in cost[c] and cost[c][i]["total"] is not None and cost[c][i]["total"] > 0
    # a store's level = median of its price / the median price of all stores that have the item, on shared items
    ref0 = {}
    for i in item_ids:
        have = [cost[o][i]["total"] for o in chains if pos(o, i)]
        if len(have) >= 2:
            ref0[i] = _median(have)
    level = {}
    for c in chains:
        ratios = [cost[c][i]["total"] / r for i, r in ref0.items() if pos(c, i)]
        level[c] = _median(ratios) if len(ratios) >= 3 else Decimal(1)
    est = {c: {} for c in chains}
    for i in item_ids:
        have = [o for o in chains if pos(o, i)]
        if not have:
            continue
        ref = _median([cost[o][i]["total"] / level[o] for o in have])
        for c in chains:
            if i not in cost[c]:
                est[c][i] = (ref * level[c]).quantize(Decimal("0.01"))
    return est


def best_plan(run, items, good, cost, common, deliv):
    """Cheapest way to buy the common items: one cart, or two carts at two chains.

    Each order pays its own fee (free above the chain's free-delivery threshold), must reach its minimum order,
    may use one of the user's coupons (min spend checked on that order alone), never holds an item of a category the
    user avoids at that chain, and needs a chain that can deliver on the asked day.
    """
    if not common:
        return None
    res = {r["chain"]: r for r in good}
    chains = list(res)
    avoid = {c: set(v or []) for c, v in (run.get("avoid") or {}).items()}
    coupons = [c for c in run.get("coupons") or [] if isinstance(c, dict)]
    min_saving = money(run.get("split_min_saving"))
    min_saving = Decimal(15) if min_saving is None else min_saving
    cat = {it["id"]: it.get("category") or "other" for it in items}
    ok_day = lambda c: deliv.get(c, {}).get("can") is not False
    allowed = lambda c, i: ok_day(c) and i in cost[c] and cat[i] not in avoid.get(c, ())
    # an estimated price (the store lacks the item) can sit in a single cart's total, but an item is never assigned
    # to a store in a split unless the store really sells it
    real = lambda c, i: allowed(c, i) and not cost[c][i].get("est")
    price = lambda c, i: cost[c][i]["total"]
    blocked = {}
    # no delivery time chosen on a site often leaves its fee unknown: then compare on the products only (as the
    # ranking does) instead of dropping that store, and suggest no split (each order's own fee would be a guess)
    fees_known = all(fee_at(res[c], sum((price(c, i) for i in common if i in cost[c]), Decimal(0))) is not None
                     for c in chains)

    def order(c, ids):
        r, s = res[c], sum((price(c, i) for i in ids), Decimal(0))
        mo = money(r.get("min_order"))
        if mo and s < mo:
            return None
        f = fee_at(r, s)
        if f is None and fees_known:
            return None
        cp, ctext = coupon_at(coupons, c, s)
        site = money(r.get("cart_total_site"))
        guess = (f == 0 and money(r.get("free_delivery_from")) is None and money(r.get("delivery_fee_base")) is None
                 and site is not None and s < site)  # free for the full cart, threshold unknown
        est_ids = [i for i in ids if cost[c][i].get("est")]
        return {"chain": c, "fee_guess": guess, "ids": list(ids), "est_ids": est_ids,
                "est_total": sum((price(c, i) for i in est_ids), Decimal(0)), "subtotal": s, "fee": f, "coupon": cp, "coupon_text": ctext,
                "total": s + (f if fees_known else 0) - cp, "free_from": money(r.get("free_delivery_from")), "min_order": mo}

    options = []
    for c in chains:
        bad = [i for i in common if not allowed(c, i)]
        if not ok_day(c):
            blocked[c] = T("cannot deliver that day")
        elif bad:
            nf = sum(1 for i in bad if i not in cost[c])
            blocked[c] = (T("{n} item(s) not sold there", n=nf) if nf else "") + ("; " if nf and nf < len(bad) else "") + (
                T("{n} item(s) you avoid there", n=len(bad) - nf) if nf < len(bad) else "")
        else:
            o = order(c, common)
            if o:
                options.append({"orders": [o], "total": o["total"]})
            else:
                blocked[c] = (T("below minimum order") if money(res[c].get("min_order"))
                              and sum((price(c, i) for i in common), Decimal(0)) < money(res[c]["min_order"])
                              else T("fee unknown"))

    def ev(x, a, b):
        ia, ib = [i for i in common if x[i] == a], [i for i in common if x[i] == b]
        if not ia or not ib:
            return None
        oa, ob = order(a, ia), order(b, ib)
        return {"orders": [oa, ob], "total": oa["total"] + ob["total"]} if oa and ob else None

    def push(x, to, frm, need):
        """Move items to `to` (cheapest extra cost per shekel moved first) until its subtotal reaches `need`."""
        s = sum((price(to, i) for i in common if x[i] == to), Decimal(0))
        for i in sorted((i for i in common if x[i] == frm and allowed(to, i)),
                        key=lambda i: (price(to, i) - price(frm, i)) / max(price(to, i), Decimal("0.01"))):
            if s >= need:
                break
            x[i], s = to, s + price(to, i)
        return s >= need

    pairs_blocked = []
    for a, b in itertools.combinations(chains, 2):
        if not fees_known:
            pairs_blocked.append({"chains": [a, b], "ids": [], "why": T("delivery fees unknown")})
            continue
        lack = [i for i in common if not real(a, i) and not real(b, i)]
        if lack:
            pairs_blocked.append({"chains": [a, b], "ids": lack,
                                  "why": T("{n} item(s) neither store has", n=len(lack))})
            continue
        marks = lambda c: {Decimal(0)} | {v for v in (money(res[c].get("min_order")), money(res[c].get("free_delivery_from")))
                                          if v} | {money(cp.get("min_spend")) or Decimal(0) for cp in coupons
                                                   if cp.get("chain") == c}
        best = None
        for ta in sorted(marks(a)):
            for tb in sorted(marks(b)):
                x = {i: a if real(a, i) and (not real(b, i) or price(a, i) <= price(b, i)) else b for i in common}
                if not (push(x, a, b, ta) and push(x, b, a, tb)):
                    continue
                cur, moved = ev(x, a, b), True
                while moved:  # single-item moves while they lower the total
                    moved = False
                    for i in common:
                        o = b if x[i] == a else a
                        if not real(o, i):
                            continue
                        old, x[i] = x[i], o
                        n = ev(x, a, b)
                        if n and (cur is None or n["total"] < cur["total"]):
                            cur, moved = n, True
                        else:
                            x[i] = old
                if cur and (best is None or cur["total"] < best["total"]):
                    best = cur
        if best:
            options.append(best)
        else:
            pairs_blocked.append({"chains": [a, b], "ids": [], "why": T("minimum order or fee rules leave no split")})

    if not options:
        return {"best": None, "blocked": blocked, "pairs_blocked": pairs_blocked, "fees_known": fees_known,
                "avoid": {c: sorted(v) for c, v in avoid.items() if v}}
    options.sort(key=lambda o: o["total"])
    singles = [o for o in options if len(o["orders"]) == 1]
    single = singles[0] if singles else None
    best = options[0]
    saves = (single["total"] - best["total"]) if single and best is not single else Decimal(0)
    split_worth = len(best["orders"]) == 2 and (single is None or saves >= min_saving)
    pick = best if split_worth or single is None else single
    hints = []
    for o in pick["orders"]:
        gap = (o["free_from"] - o["subtotal"]) if o["free_from"] else None
        if gap and gap > 0 and o["fee"] and gap < o["fee"]:
            hints.append({"chain": o["chain"], "add": gap, "gain": o["fee"], "why": T("free delivery")})
        for cp in coupons:
            ms, v = money(cp.get("min_spend")), money(cp.get("amount"))
            if cp.get("chain") == o["chain"] and ms and v and o["subtotal"] < ms and ms - o["subtotal"] < v:
                hints.append({"chain": o["chain"], "add": ms - o["subtotal"], "gain": v, "why": cp.get("text") or T("coupon")})
    return {"best": best, "single": single, "pick": pick, "saves": saves, "split_worth": split_worth,
            "min_saving": min_saving, "fees_known": fees_known, "options": options, "blocked": blocked, "pairs_blocked": pairs_blocked,
            "hints": hints,
            "avoid": {c: sorted(v) for c, v in avoid.items() if v}, "coupons": coupons, "n": len(common)}


def build(run):
    items = run.get("items") or []
    names = run.get("chains") or {}
    results = [r for r in run.get("results") or [] if r.get("chain")]
    good = [r for r in results if r.get("status") in OK]
    label = lambda c: (names.get(c, {}).get("name") or names.get(c, {}).get("name_he") or names.get(c, {}).get("name_en") or c)

    # cost[chain][item_id] = {"total" (for exactly the asked quantity), "raw" (what the cart charges), "unit", "promo",
    #                         "match", "name", "qty", "url", "weight"}
    # cartcheck.comparable is the one rule: per kg x asked weight (loose or in packs of a known weight), other sizes scaled.
    by_id = {it["id"]: it for it in items}
    cost = {}
    for r in good:
        per = {}
        for iid, lines in cartcheck.by_item(r).items():
            lines = [ln for ln in lines if money(ln.get("line_total")) is not None]
            if iid not in by_id or not lines:
                continue
            ln = lines[0]
            total, info = cartcheck.comparable(by_id[iid], lines)
            per[iid] = {"total": total if total is not None else info["raw"], "raw": info["raw"],
                        "unit": money(ln.get("unit_price")), "weight": info["weight"],
                        "promo": next((x.get("promo_text") for x in lines if x.get("promo_text")), None),
                        "sf": info["sf"], "size": ln.get("size"), "note": ln.get("note"),
                        "match": "substitution" if any(x.get("match") == "substitution" for x in lines)
                        else (ln.get("match") or "equivalent"),
                        "name": " + ".join(dict.fromkeys(str(x.get("product_name") or "") for x in lines)),
                        "url": next((x.get("product_url") for x in lines
                                     if re.match(r"https?://", str(x.get("product_url") or ""))), None),
                        "kg": ln.get("unit") == "kg", "lines": len(lines),
                        "qty": " + ".join(f"{x.get('qty') or ''} {'kg' if x.get('unit') == 'kg' else ''}".strip()
                                          for x in lines)}
        cost[r["chain"]] = per

    fee = {r["chain"]: money(r.get("delivery_fee")) for r in good}
    like = lambda c, i: i in cost[c]  # similar items (substitutions) count, marked in the table
    similar = {c: sum(1 for e in cost[c].values() if e["match"] == "substitution") for c in cost}
    chains = [r["chain"] for r in good]
    common = [it["id"] for it in items if chains and all(like(c, it["id"]) for c in chains)]
    coverage = (Decimal(len(common)) / len(items) * 100) if items else Decimal(0)

    found_any = [it["id"] for it in items if any(it["id"] in cost[c] for c in chains)]
    est = estimate_missing(chains, cost, found_any)
    cost_full = {c: dict(cost[c], **{i: {"total": v, "raw": v, "est": True, "match": "estimate", "name": "", "url": None,
                                          "unit": None, "weight": None, "promo": None, "note": None, "size": None,
                                          "sf": None, "kg": False, "lines": 0, "qty": ""} for i, v in est[c].items()})
                 for c in chains}
    ranking = []
    for c in chains:
        sub = sum((cost[c][i]["total"] for i in common), Decimal(0))
        # the whole list: what the store has at its own prices, what it lacks estimated from the other stores
        full = sum((cost[c][i]["total"] for i in cost[c]), Decimal(0)) + sum(est[c].values(), Decimal(0))
        # same rule as the plan (fee_at): the fee the site showed belongs to the cart it showed it for, not to every size
        rc = next(r for r in good if r["chain"] == c)
        fee[c] = fee_at(rc, full) if fee[c] is not None or money(rc.get("delivery_fee_base")) is not None else None
        ranking.append({"chain": c, "common_total": sub, "fee": fee[c], "full_total": full,
                        "est_n": len(est[c]), "est_total": sum(est[c].values(), Decimal(0)),
                        "with_fee": full + (fee[c] or 0),
                        "cart_total_site": money(next(r for r in good if r["chain"] == c).get("cart_total_site")),
                        "covered": sum(1 for it in items if it["id"] in cost[c]),
                        "similar": similar[c],
                        "missing": len([m for m in next(r for r in good if r["chain"] == c).get("missing") or []]),
                        "discounts": next(r for r in good if r["chain"] == c).get("cart_discounts") or []})
    # a missing fee is not zero: if any fee is unknown, rank on products only (and say so)
    fees_known = all(x["fee"] is not None for x in ranking)
    key = "with_fee" if fees_known else "full_total"
    for x in ranking:
        x["rank_total"] = x[key]
    ranking.sort(key=lambda x: x["rank_total"])
    # a winner when the stores hold (almost) the same list, or when the exact comparison on the shared items and the
    # estimated one on the whole list name the same store
    exact_best = min(ranking, key=lambda x: x["common_total"])["chain"] if ranking and common else None
    winner = (ranking[0]["chain"] if len(ranking) > 1 and (coverage >= 90 or ranking[0]["chain"] == exact_best) else None)

    # best plan: one cart or two (fees by free-delivery threshold, minimum order, your coupons, avoid rules, delivery day)
    want = run.get("delivery") or {}
    deliv = {r["chain"]: delivery_of(r, want) for r in results}
    for r in results:
        if r.get("status") == "no_slot":
            deliv[r["chain"]]["can"] = False
    # the plan covers the whole list (every item found in at least one cart): a single cart prices what its store lacks
    # with an estimate, a split only buys items where they are sold. `plan_exact` = the same on the items every store
    # has, no estimates at all (the exact side note)
    dv = deliv if want.get("date") else {}
    plan = best_plan(run, items, good, cost_full, found_any, dv)
    plan_exact = (best_plan(run, items, good, cost, common, dv)
                  if len(chains) > 1 and len(found_any) > len(common) else None)

    # items not in every cart: left out of the comparison so every store is compared on the same products
    left_out = []
    for it in items:
        if it["id"] in common or it["id"] not in found_any:
            continue
        have = sorted(((c, cost[c][it["id"]]) for c in chains if it["id"] in cost[c]), key=lambda x: x[1]["total"])
        why = {}
        for r in good:
            for m in r.get("missing") or []:
                if m.get("item_id") == it["id"]:
                    why[r["chain"]] = T(m.get("reason") or "not found")
        left_out.append({"item": it, "have": have, "why": {c: why.get(c, T("not found")) for c in chains
                                                           if it["id"] not in cost[c]}})
    issues = cartcheck.review(items, results)

    # biggest price gaps per item
    gaps = []
    for it in items:
        vals = [(c, cost[c][it["id"]]["total"]) for c in chains if like(c, it["id"])]
        if len(vals) >= 2:
            lo, hi = min(vals, key=lambda v: v[1]), max(vals, key=lambda v: v[1])
            if hi[1] > lo[1]:
                gaps.append({"item": it, "cheap": lo, "dear": hi, "diff": hi[1] - lo[1]})
    gaps.sort(key=lambda g: g["diff"], reverse=True)

    # quantity deals the asked quantity does not reach (e.g. asked 1, "2 for 36"): offer, never added
    offers = []
    for r in good:
        for ln in r.get("lines") or []:
            pd = ln.get("promo_deal") if isinstance(ln.get("promo_deal"), dict) else None
            if not pd or not ln.get("item_id"):
                continue
            n, deal, q = money(pd.get("qty")), money(pd.get("total")), money(ln.get("qty"))
            unit, cur = cartcheck.money(ln.get("unit_price")), money(ln.get("line_total"))
            if not (n and deal and q and unit and cur is not None) or n <= 0:
                continue
            kg = ln.get("unit") == "kg"
            if kg:
                # weight deal = per-kg price from a minimum weight ("2 kg for 50" / "24.90 per kg from 2 kg")
                if q >= n:
                    continue
                to, new = n, deal
                cur = (unit * q).quantize(Decimal("0.01"))  # asked weight at the regular per-kg price
            else:
                if n != n.to_integral_value() or q != q.to_integral_value() or q % n == 0:
                    continue
                to = (q // n + 1) * n
                new = (to // n) * deal + (to % n) * unit
            saves = (to * unit - new).quantize(Decimal("0.01"))
            if saves > 0:
                # cheaper = taking more costs the same or less than the asked quantity costs now (free extra units)
                offers.append({"chain": r["chain"], "item_id": ln["item_id"], "name": ln.get("product_name"),
                               "product_code": ln.get("product_code"), "url": ln.get("product_url"),
                               "img": ln.get("image_url"),
                               "from_qty": q, "to_qty": to, "kg": kg, "now": cur, "new": new, "extra": new - cur,
                               "saves": saves, "cheaper": new <= cur,
                               # worth = the extra spent is less than what the deal saves on the bigger quantity
                               "worth": new > cur and saves > new - cur,
                               "deal_each": (deal / n).quantize(Decimal("0.01")), "text": pd.get("text")})
    offers.sort(key=lambda o: (not o["cheaper"], not o["worth"], -o["saves"]))

    # promos on usual items (CHECK results)
    usual = {u["id"]: u for u in run.get("usual") or []}
    checks = {}
    for r in results:
        for ch in r.get("checks") or []:
            checks.setdefault(ch.get("item_id"), {})[r["chain"]] = ch
    deals = []
    for hid in list(usual) + [h for h in checks if h not in usual]:
        per = checks.get(hid, {})
        priced = [(c, money(v.get("unit_price")), v) for c, v in per.items() if money(v.get("unit_price")) is not None]
        promos = [(c, p, v) for c, p, v in priced if v.get("promo_text")]
        # off = how much below the regular price the promotion is, per unit (best chain)
        off = Decimal(0)
        for c, p, v in promos:
            reg = money(v.get("regular_price"))
            deal = v.get("promo_deal") or {}
            dq, dt = money(deal.get("qty")), money(deal.get("total"))
            each = (dt / dq).quantize(Decimal("0.01")) if dq and dt else p
            if reg and each < reg:
                off = max(off, reg - each)
        img = next((v.get("image_url") for _, v in per.items() if re.match(r"https?://", str(v.get("image_url") or ""))),
                   None)
        deals.append({"id": hid, "item": usual.get(hid, {"name": hid}), "priced": priced, "promos": promos,
                      "off": off, "image": img, "checked": bool(per)})
    deals.sort(key=lambda d: (not d["promos"], not d["priced"], -d["off"], -(d["item"].get("score") or 0)))

    # delivery on the asked day, and deals that end before it
    deliver_best = None
    if want.get("date") and ranking and deliv.get(ranking[0]["chain"], {}).get("can") is not True:
        deliver_best = next((x for x in ranking if deliv[x["chain"]]["can"] is True), None)
    expiring = []
    if want.get("date"):
        for r in good:
            for ln in r.get("lines") or []:
                u = str(ln.get("promo_until") or "")
                if re.match(r"\d{4}-\d{2}-\d{2}$", u) and u < want["date"]:
                    expiring.append({"chain": r["chain"], "name": ln.get("product_name"), "until": u,
                                     "promo": ln.get("promo_text")})

    return dict(items=items, label=label, results=results, good=good, cost=cost, chains=chains, common=common,
                coverage=coverage, ranking=ranking, fees_known=fees_known, winner=winner, plan=plan, plan_exact=plan_exact, est=est,
                found_any=found_any, gaps=gaps[:5], deals=deals, offers=offers, left_out=left_out, issues=issues,
                want=want, deliv=deliv, deliver_best=deliver_best, expiring=expiring,
                source=run.get("source_chain"), run_id=run.get("run_id"), flags=run.get("price_flags") or [], date=run.get("date"))


CSS = """
:root{--bg:#f6f6f3;--card:#fff;--ink:#1d1d1f;--mute:#6e6e73;--line:#e4e4e8;--soft:#f0f0ed;
--good:#1f8a4c;--goodbg:#e4f3ea;--warn:#a85800;--warnbg:#fff1dc;--bad:#c0392b;--badbg:#fdecea;
--accent:#3a5bd9;--accentbg:#ecf0fd;--sim:#6a4fc7;--simbg:#f0ecfb}
@media (prefers-color-scheme:dark){:root{--bg:#121214;--card:#1c1c1f;--ink:#f2f2f4;--mute:#9a9aa2;--line:#2d2d33;
--soft:#242428;--good:#4cc27e;--goodbg:#15301f;--warn:#f0a24a;--warnbg:#36270f;--bad:#ff6b5e;--badbg:#3a1714;
--accent:#8ea2ff;--accentbg:#1f2547;--sim:#b7a2ff;--simbg:#2a2245}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif}
main{max-width:1180px;min-width:0;overflow-wrap:anywhere;margin:0 auto;padding:24px 18px 70px}
h1{font-size:25px;margin:0}h2{font-size:19px;margin:0 0 4px}h3{font-size:15px;margin:0 0 6px}
section{margin-top:30px;scroll-margin-top:64px}.sub{color:var(--mute);font-size:13.5px}.mute{color:var(--mute)}
.meta{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.chip{font-size:12.5px;padding:2px 10px;border-radius:20px;
background:var(--card);border:1px solid var(--line);color:var(--mute)}
nav.tabs{position:sticky;top:0;z-index:5;background:var(--bg);display:flex;gap:4px;overflow-x:auto;
padding:10px 0;margin-top:14px;border-bottom:1px solid var(--line)}
nav.tabs a{white-space:nowrap;text-decoration:none;color:var(--ink);font-size:13.5px;padding:5px 12px;border-radius:20px}
nav.tabs a:hover{background:var(--soft)}nav.tabs .n{color:var(--mute);margin-inline-start:4px}
.box{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px 20px}
.verdict{border:2px solid var(--good);background:linear-gradient(0deg,var(--card),var(--goodbg));margin-top:18px}
.verdict .lead{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--good);font-weight:700}
.verdict .what{font-size:24px;font-weight:700;margin:4px 0}.verdict .why{font-size:15px}
.verdict.plain{border-color:var(--line);background:var(--card)}
.btns{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}
a.btn{display:inline-block;text-decoration:none;background:var(--good);color:#fff;font-weight:600;font-size:14px;
padding:8px 14px;border-radius:10px}a.btn.sec{background:var(--soft);color:var(--ink);border:1px solid var(--line)}
.note{margin-top:12px;padding:10px 14px;border-radius:12px;font-size:14px}
.note.warn{background:var(--warnbg);color:var(--ink);border-inline-start:4px solid var(--warn)}
.note.bad{background:var(--badbg);border-inline-start:4px solid var(--bad)}
.note.info{background:var(--accentbg);border-inline-start:4px solid var(--accent)}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(230px,100%),1fr));gap:12px;margin-top:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px;display:flex;
flex-direction:column;gap:3px}.card.win{border:2px solid var(--good)}.card.off{opacity:.75;border-style:dashed}
.card .top{display:flex;justify-content:space-between;align-items:center;gap:6px}.card .nm{font-weight:700;font-size:16px}
.rank{font-size:12px;font-weight:700;padding:1px 8px;border-radius:10px;background:var(--soft);color:var(--mute)}
.card.win .rank{background:var(--good);color:#fff}.card .big{font-size:26px;font-weight:750;line-height:1.2;margin-top:4px}
.card .diff{font-size:13px;color:var(--bad);font-weight:600}.card.win .diff{color:var(--good)}
.card .l{font-size:13px;color:var(--mute)}.card .l b{color:var(--ink);font-weight:600}.card a.btn{margin-top:8px;text-align:center}
.seg{display:flex;height:8px;border-radius:4px;overflow:hidden;background:var(--line);margin:8px 0 2px}
.seg i{display:block;height:100%}.seg .e{background:var(--good)}.seg .s{background:var(--sim)}
.legend{font-size:12px;color:var(--mute)}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-inline-end:4px}
.pill{display:inline-block;font-size:11.5px;line-height:1.5;padding:0 7px;border-radius:9px;margin:3px 3px 0 0}
.p-promo{background:var(--warnbg);color:var(--warn)}.p-sub{background:var(--simbg);color:var(--sim)}
.p-bad{border:1px solid var(--bad);color:var(--bad)}.p-good{background:var(--goodbg);color:var(--good)}
.wrap{overflow-x:auto;border:1px solid var(--line);border-radius:14px;background:var(--card);margin-top:12px}
table{width:100%;border-collapse:separate;border-spacing:0}th,td{padding:9px 11px;border-bottom:1px solid var(--line);
text-align:start;vertical-align:top}thead th{font-size:12.5px;color:var(--mute);font-weight:600;background:var(--soft);
position:sticky;top:0;z-index:1}tbody tr:last-child td{border-bottom:0}tfoot td{background:var(--soft);font-weight:600;
border-bottom:0;border-top:1px solid var(--line)}tfoot .u{font-weight:400}
.num{white-space:nowrap;font-variant-numeric:tabular-nums}.u{color:var(--mute);font-size:12px}
td.num .u,td.num .pill,td.num div{white-space:normal;overflow-wrap:anywhere}td.num .v{white-space:nowrap}
#prod td.num{min-width:140px;max-width:220px}#prod td.prod{max-width:240px}
td.best{background:var(--goodbg)}td.best .v{color:var(--good)}.v{font-weight:650}
td.miss{color:var(--mute);font-size:13px}td.prod{min-width:180px}
#prod td.prod{position:sticky;inset-inline-start:0;background:var(--card);z-index:1;box-shadow:1px 0 0 var(--line)}
#prod thead th:first-child{position:sticky;inset-inline-start:0;z-index:2}
tr.cat td{background:var(--soft);font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--mute)}
.save{color:var(--good);font-weight:650}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:12px}
.tools input,.tools select{font:inherit;font-size:14px;padding:6px 10px;border-radius:10px;border:1px solid var(--line);
background:var(--card);color:var(--ink)}.tools input{min-width:200px;flex:1;max-width:320px}
.fbtn{font:inherit;font-size:13px;padding:5px 11px;border-radius:20px;border:1px solid var(--line);background:var(--card);
color:var(--ink);cursor:pointer}.fbtn[aria-pressed=true]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.fbtn .n{opacity:.65;margin-inline-start:3px}.count{font-size:13px;color:var(--mute);margin-inline-start:auto}
.bar{height:6px;border-radius:3px;background:var(--line);overflow:hidden;min-width:80px}.bar i{display:block;height:100%;
background:var(--accent)}.bar.pick i{background:var(--good)}
.tags{display:flex;flex-wrap:wrap;gap:4px;margin-top:3px}.tag{font-size:12.5px;padding:1px 8px;border-radius:8px;
background:var(--soft);border:1px solid var(--line)}.tag.rm{text-decoration:line-through;color:var(--mute)}
.chk{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(320px,100%),1fr));gap:12px;margin-top:12px}
.chk ul{margin:0;padding-inline-start:18px}.chk li{margin:4px 0;font-size:14px}.chk li.k-bad::marker{color:var(--bad)}
.chk li.k-warn::marker{color:var(--warn)}.chk .names{color:var(--mute)}
.deals{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(210px,100%),1fr));gap:12px;margin-top:12px}
.deal{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px;display:flex;
flex-direction:column;gap:4px}.deal.on{border:2px solid var(--warn)}
.deal .pic{height:130px;display:flex;align-items:center;justify-content:center;background:#fff;border-radius:10px;
overflow:hidden}.deal .pic a{display:contents}.deal img{max-width:100%;max-height:130px;object-fit:contain}
.deal .ph{font-size:44px;font-weight:700;color:var(--mute)}.deal .dn{font-weight:650;font-size:14.5px;line-height:1.35}
.deal ul{list-style:none;margin:4px 0 0;padding:0}.deal li{display:flex;flex-wrap:wrap;justify-content:space-between;
gap:2px 8px;font-size:13.5px;padding:3px 6px;border-radius:8px}.deal li>div{flex-basis:100%}
.deal li.best{background:var(--goodbg)}.deal li.best .num a{color:var(--good);font-weight:700}
img.th{width:36px;height:36px;object-fit:contain;vertical-align:middle;margin-inline-end:6px;background:#fff;border-radius:6px}
details summary{cursor:pointer;color:var(--accent);font-size:13.5px;margin-top:8px}
.flow{margin-top:12px;max-width:560px;padding:8px 18px}
.fl{display:flex;justify-content:space-between;gap:16px;padding:7px 0;border-bottom:1px solid var(--line)}
.fl:last-child{border-bottom:0}.fl.minus b{color:var(--good)}.fl.plus b{color:var(--bad)}.fl.sum{font-weight:700}
.fl.good{font-size:19px;color:var(--good)}h3.mv{margin-top:20px}
.apply{margin-top:16px;padding:16px 18px;border:2px solid var(--accent);border-radius:14px;background:var(--accentbg)}
.apply .btns{margin-top:0}a.btn.big{font-size:16px;padding:11px 22px;background:var(--accent)}
.copy{font:inherit;font-size:14px;padding:8px 14px;border-radius:10px;border:1px solid var(--line);background:var(--card);
color:var(--ink);cursor:pointer}.apply code{display:inline-block;margin:10px 0 6px;font-size:13px;user-select:all}
a{color:var(--accent)}.foot{margin-top:40px;color:var(--mute);font-size:13px;text-align:center}
@media (max-width:640px){.verdict .what{font-size:20px}.card .big{font-size:22px}main{padding:16px 10px 50px}}
@media print{nav.tabs,.tools,.btns,a.btn{display:none}body{background:#fff}tr.it{display:table-row!important}
.box,.card,.wrap{break-inside:avoid}}
"""

JS = """
document.querySelectorAll('[data-copy]').forEach(b=>b.addEventListener('click',()=>{
 const done=()=>{b.textContent=b.dataset.done};
 const pick=()=>{const c=b.closest('.apply').querySelector('code');getSelection().selectAllChildren(c)};
 if(navigator.clipboard)navigator.clipboard.writeText(b.dataset.copy).then(done,pick);else pick()}));
(()=>{const t=document.getElementById('prod');if(!t)return;const tb=t.tBodies[0];
const rows=[...tb.querySelectorAll('tr.it')],cats=[...tb.querySelectorAll('tr.cat')];
const st={f:'all',q:'',sort:'list',cat:''};const q=s=>document.querySelector(s);
function show(){let n=0;const test=r=>{const d=r.dataset;
 if(st.f==='diff'&&!(+d.gap>0))return false;if(st.f==='miss'&&d.miss!=='1')return false;
 if(st.f==='promo'&&d.promo!=='1')return false;if(st.f==='sim'&&d.sim!=='1')return false;
 if(st.f==='common'&&d.common!=='1')return false;if(st.cat&&d.cat!==st.cat)return false;
 if(st.q&&!d.name.includes(st.q))return false;return true};
 const key={list:r=>+r.dataset.idx,gap:r=>-(+r.dataset.gap),name:r=>r.dataset.name,
  cat:r=>r.dataset.catn+'|'+String(r.dataset.idx).padStart(4,'0')}[st.sort];
 const s=rows.slice().sort((a,b)=>{const x=key(a),y=key(b);return x<y?-1:x>y?1:0});
 const grouped=st.sort==='cat';cats.forEach(c=>c.remove());let last=null;
 s.forEach(r=>{const ok=test(r);r.style.display=ok?'':'none';if(ok)n++;
  if(grouped&&ok&&r.dataset.cat!==last){last=r.dataset.cat;const c=cats.find(c=>c.dataset.cat===last);if(c)tb.appendChild(c)}
  tb.appendChild(r)});
 const e=q('#noprod');if(e)e.style.display=n?'none':'';const pc=q('#pcount');pc.textContent=pc.dataset.t.replace('{n}',n).replace('{total}',rows.length)}
document.querySelectorAll('.fbtn').forEach(b=>b.addEventListener('click',()=>{
 document.querySelectorAll('.fbtn').forEach(x=>x.setAttribute('aria-pressed','false'));
 b.setAttribute('aria-pressed','true');st.f=b.dataset.f;show()}));
q('#psearch').addEventListener('input',e=>{st.q=e.target.value.trim().toLowerCase();show()});
q('#psort').addEventListener('change',e=>{st.sort=e.target.value;show()});
const c=q('#pcat');if(c)c.addEventListener('change',e=>{st.cat=e.target.value;show()});
document.querySelectorAll('[data-goto]').forEach(a=>a.addEventListener('click',()=>{
 const b=document.querySelector(`.fbtn[data-f="${a.dataset.goto}"]`);if(b)b.click()}));show()})();
"""

CATS = {"produce": "Fruit & vegetables", "meat": "Meat", "fish": "Fish", "bakery": "Bakery", "dairy": "Dairy & eggs",
        "frozen": "Frozen", "dry": "Pantry", "drinks": "Drinks", "cleaning": "Cleaning & home", "other": "Other"}
CAT_ORDER = list(CATS)


def bdi(s):
    return f"<bdi>{esc(s)}</bdi>"


def split_info(d, p):
    """Where a recommended split gets its saving from, compared with the best single cart.

    saves = price_gain - fee_extra + coupon_gain (all exact). `rows` = the items bought at another store than the
    single cart's, biggest saving first; `similar_gain` / `estimated_gain` = the part of price_gain that rests on
    another brand or size, or on a price the single store does not have (estimated).
    """
    pk, single = (p or {}).get("pick"), (p or {}).get("single")
    if not pk or len(pk["orders"]) != 2 or not single:
        return None
    base = single["orders"][0]
    c0 = base["chain"]
    unsure = {(c, x.get("item_id")) for c, lst in (d.get("issues") or {}).items() for x in lst
              if x.get("kind") == "pack_weight_unknown"}

    def entry(c, i):
        return d["cost"].get(c, {}).get(i)

    def price(c, i):
        e = entry(c, i)
        return e["total"] if e else d["est"].get(c, {}).get(i)

    rows = []
    for o in pk["orders"]:
        c = o["chain"]
        for i in o["ids"]:
            was, now = price(c0, i), price(c, i)
            if c == c0 or was is None or now is None:
                continue
            a, b = entry(c0, i), entry(c, i)
            rows.append({"id": i, "to": c, "was": was, "now": now, "gain": was - now,
                         "estimated": a is None,
                         "similar": bool(a) and "substitution" in (a["match"], b["match"]),
                         "note": str((b or {}).get("note") or "").removeprefix("similar:").strip(),
                         "unsure": (c, i) in unsure or (c0, i) in unsure})
    rows.sort(key=lambda x: -x["gain"])
    fee = lambda o: (o["fee"] or Decimal(0)) if p.get("fees_known", True) else Decimal(0)
    return {"base": c0, "rows": rows, "single_total": single["total"], "split_total": pk["total"],
            "saves": single["total"] - pk["total"],
            "price_gain": base["subtotal"] - sum((o["subtotal"] for o in pk["orders"]), Decimal(0)),
            "fee_extra": sum((fee(o) for o in pk["orders"]), Decimal(0)) - fee(base),
            "coupon_gain": sum((o["coupon"] for o in pk["orders"]), Decimal(0)) - base["coupon"],
            "similar_gain": sum((x["gain"] for x in rows if x["similar"]), Decimal(0)),
            "estimated_gain": sum((x["gain"] for x in rows if x["estimated"]), Decimal(0))}


def apply_command(run_id):
    return f"/basket-compare:shop apply split {run_id}"


def apply_box(run_id):
    """The button that hands the split to Claude: a claude-cli:// link (the prompt is typed in, the user presses
    Enter) and the same command to copy. A page cannot change a cart itself."""
    if not run_id:
        return ""
    cmd = apply_command(run_id)
    return (f"<div class='apply'><div class='btns'><a class='btn big' href='claude-cli://open?q={quote(cmd, safe='')}'>"
            f"{T('Apply this split')}</a>"
            f"<button type='button' class='copy' data-copy='{esc(cmd)}' data-done='{esc(T('Copied'))}'>"
            f"{T('Copy command')}</button></div>"
            f"<code>{esc(cmd)}</code><div class='u'>"
            + T("The button opens Claude Code in a terminal with this command typed in: press Enter. In the Claude app, "
                "copy it and paste it into a chat. Claude shows the changes and asks before touching a cart, adds at "
                "one store first and removes from the other only what arrived. Nothing is ordered or paid.")
            + "</div></div>")


def split_html(d, p, s, names, plink, btn):
    """The "where does the saving come from" block of a recommended split."""
    L = d["label"]
    pk = p["pick"]
    money_line = lambda label, value, cls="": (f"<div class='fl {cls}'><span>{label}</span>"
                                               f"<b class='num'>{value}</b></div>")
    signed = lambda v: ("−" if v >= 0 else "+") + fmt(abs(v))
    out = ["<div class='box flow'>",
           money_line(T("Everything at {store}", store=bdi(L(s["base"]))), fmt(s["single_total"])),
           money_line(T("{n} items bought at the other store: price difference", n=len(s["rows"])),
                      signed(s["price_gain"]), "minus"),
           money_line(T("Extra delivery fees"), ("+" if s["fee_extra"] >= 0 else "−") + fmt(abs(s["fee_extra"])), "plus")]
    if s["coupon_gain"]:
        out.append(money_line(T("Coupons"), signed(s["coupon_gain"]), "minus"))
    out += [money_line(T("Split total"), fmt(s["split_total"]), "sum"),
            money_line(T("You save"), fmt(s["saves"]), "sum good"), "</div>"]

    doubt = s["similar_gain"] + s["estimated_gain"]
    if doubt > 0:
        rest = s["saves"] - doubt
        out.append("<div class='note " + ("warn" if rest < p["min_saving"] else "info") + "'>"
                   + T("<b>{amount}</b> of the difference comes from similar products (another brand or size) or "
                       "estimated prices.", amount=fmt(doubt)) + " "
                   + (T("Counting identical products only, the split still saves <b>{amount}</b>.", amount=fmt(rest))
                      if rest > 0 else
                      T("Counting identical products only, the split costs <b>{amount}</b> more.", amount=fmt(-rest)))
                   + "</div>")

    for o in pk["orders"]:
        c = o["chain"]
        rows = [x for x in s["rows"] if x["to"] == c]
        if not rows:
            continue
        out.append(f"<h3 class='mv'>{T('Buy these at {stores}', stores=bdi(L(c)))}</h3><div class='wrap'><table>"
                   f"<thead><tr><th>{T('Product')}</th><th>{bdi(L(s['base']))}</th><th>{bdi(L(c))}</th>"
                   f"<th>{T('You save')}</th></tr></thead><tbody>")
        for x in rows:
            pills = ""
            if x["similar"]:
                # the two generic notes of the fast fill say nothing about how the product differs
                why = "" if x["note"].startswith(("same product as", "pack weight not")) else x["note"]
                pills += f"<span class='pill p-sub'>{T('similar')}{': ' + bdi(why) if why else ''}</span>"
            if x["unsure"]:
                pills += f"<span class='pill p-bad'>{T('pack weight not confirmed')}</span>"
            was = ("~" if x["estimated"] else "") + fmt(x["was"])
            gain = (f"<span class='save'>{fmt(x['gain'])}</span>" if x["gain"] >= 0
                    else f"<span class='u'>+{fmt(-x['gain'])}</span>")
            out.append(f"<tr><td class='prod'>{bdi(names.get(x['id'], x['id']))}{pills}</td>"
                       f"<td class='num'>{plink(s['base'], x['id'], was)}</td>"
                       f"<td class='num'>{plink(c, x['id'], fmt(x['now']))}</td><td class='num'>{gain}</td></tr>")
        out.append("</tbody></table></div>")

    out.append("<div class='cards'>")
    for o in pk["orders"]:
        fee = (T("free delivery") if o["fee"] == 0 else T("delivery {amount}", amount=fmt(o['fee'])))
        cp = f" · {bdi(o['coupon_text'])} −{fmt(o['coupon'])}" if o["coupon"] else ""
        out.append(f"<div class='card win'><div class='top'><span class='nm'>{bdi(L(o['chain']))}</span>"
                   f"<span class='rank'>{T('{n} items', n=len(o['ids']))}</span></div><div class='big num'>"
                   f"{fmt(o['total'])}</div><div class='l'>{T('products {amount}', amount=fmt(o['subtotal']))}"
                   f" · {fee}{cp}</div>"
                   + (fee_warning(d, o) if o.get("fee_guess") else "")
                   + f"<details><summary>{T('All items in this cart')}</summary><div class='tags'>"
                   + "".join(f"<span class='tag'>{plink(o['chain'], i, names[i])}</span>" for i in o["ids"])
                   + f"</div></details>{btn(o['chain'])}</div>")
    out.append("</div>")
    out.append(apply_box(d.get("run_id")))
    return "".join(out)


def fee_warning(d, o):
    site = next((r.get("cart_total_site") for r in d["results"] if r.get("chain") == o["chain"]), None)
    return ("<div class='note warn'>" + T("Delivery was free for the whole cart ({total}); for this smaller order it "
                                          "may cost more. Check in the cart.", total=fmt(money(site))) + "</div>")


def render(d):
    L = d["label"]
    items, cs, cost, r = d["items"], d["chains"], d["cost"], d["ranking"]
    names = {it["id"]: it["name"] for it in items}
    by = {res["chain"]: res for res in d["results"]}
    cart_url = {c: res.get("cart_url") for c, res in by.items()
                if re.match(r"https?://", str(res.get("cart_url") or ""))}
    btn = lambda c, cls="btn": (f"<a class='{cls}' href='{esc(cart_url[c])}' target='_blank' rel='noopener'>"
                                + T("Open {store} cart", store=bdi(L(c))) + " ↗</a>" if c in cart_url else "")
    n_items, common = len(items), set(d["common"])
    pe, ps = d["plan_exact"], d["plan"]
    # main answer: the whole list, a price a store lacks estimated from the other stores (marked "~"); the plan on only
    # the items every store has is the exact side note
    p = ps if ps and ps.get("pick") else pe
    plink = lambda c, iid, text: link((cost.get(c, {}).get(iid) or {}).get("url"), text)
    pk = (p or {}).get("pick")
    nowhere = [it for it in items if it["id"] not in d["found_any"]]
    rtl = LANG.split("-")[0] in RTL
    out = [f"<!doctype html><html lang='{esc(LANG)}' dir='{'rtl' if rtl else 'ltr'}'><head><meta charset='utf-8'>"
           f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>{T('Cart comparison {date}', date=esc(d['date']))}</title><style>{CSS}</style></head><body><main>"]

    # header
    chips = [esc(day(d["date"]) if d["date"] else ""), T("{n} items", n=n_items),
             T("{n} of {total} carts filled", n=len(d['good']), total=len(d['results']))]
    if d["want"].get("date"):
        w = d["want"].get("window")
        chips.append(T("delivery {day}", day=esc(day(d["want"]["date"])))
                     + (", " + esc(T(w) if w in ("morning", "afternoon", "evening") else w)
                        if w not in (None, "any") else ""))
    if d["source"]:
        chips.append(T("list copied from the {store} cart", store=bdi(L(d['source']))))
    out.append(f"<header><h1>{T('Where to buy your list')}</h1><div class='meta'>"
               + "".join(f"<span class='chip'>{c}</span>" for c in chips if c) + "</div></header>")

    # check-before-ordering items, grouped per chain (built first: the nav shows its count)
    checks = {}
    add = lambda c, kind, h: checks.setdefault(c, []).append((kind, h))
    for res in d["results"]:
        c = res["chain"]
        if res.get("status") not in OK:
            extra = f" ({esc(d['deliv'][c]['text'])})" if res.get("status") == "no_slot" else ""
            add(c, "bad", T("Not filled: {status}", status=esc(res.get('status'))) + f" — {esc(res.get('message'))}{extra}"
                + (" " + T("Run <code>shop-login</code>, then /shop again.") if res.get("status") == "needs_login" else ""))
            continue
        miss = [m for m in res.get("missing") or []]
        if miss:
            nm = ", ".join(bdi(names.get(m.get("item_id"), m.get("item_id"))) for m in miss)
            why = {m.get("reason") for m in miss}
            add(c, "warn", T("<b>{n} not in this cart</b>", n=len(miss))
                + (f" ({esc(T(next(iter(why)) or 'not found'))})" if len(why) == 1 else "") + f": <span class='names'>{nm}</span>")
            for m in miss:
                if m.get("note"):
                    add(c, "info", f"{bdi(names.get(m.get('item_id'), m.get('item_id')))}: {esc(m.get('note'))}")
        if res.get("preexisting_lines") and c != d["source"]:
            add(c, "warn", T("{n} items were already in the cart before this run (not counted, still in the cart):",
                             n=len(res['preexisting_lines'])) + " " + ", ".join(link(x.get("product_url"), x.get("product_name"))
                                                     for x in res["preexisting_lines"]))
        if money(res.get("delivery_fee")) is None:
            add(c, "warn", T("Delivery / handling fee not read: its total may be too low. Check the fee in the cart."))
        mo, tot = money(res.get("min_order")), money(res.get("cart_total_site"))
        if mo and tot is not None and tot < mo:
            add(c, "bad", T("Cart {total} is below the minimum order {min}.", total=fmt(tot), min=fmt(mo)))
    for e in d["expiring"]:
        add(e["chain"], "warn", T("{product}: promotion {promo} ends {until}, before the delivery on {day}; the regular "
                                  "price may be charged.", product=bdi(e['name']), promo=bdi(e['promo'] or ''),
                                  until=esc(day(e['until'])), day=esc(day(d['want']['date']))))
    for c, v in d["deliv"].items():
        if d["want"].get("date") and v["can"] is None and c in cs:
            add(c, "warn", T("{text}: check the delivery day on the site.", text=esc(v['text'])))
    for f in d["flags"]:
        add(f.get("chain"), "info", T("{product}: site price {site} vs official price file {file} ({pct}%). Worth a look.",
                                      product=bdi(names.get(f.get('item_id'), f.get('item_id'))), site=esc(f.get('site')),
                                      file=esc(f.get('file')), pct=esc(f.get('diff_pct'))))
    sev = {"fix": "bad", "check": "warn", "info": "info"}
    for c, lst in (d.get("issues") or {}).items():
        for x in lst:
            nm = names.get(x.get("item_id"), x.get("item_id"))
            add(c, sev.get(x.get("severity"), "info"),
                (f"{bdi(nm)} ({link(x.get('product_url'), x.get('product_name'))}): " if x.get("item_id") else "")
                + esc(x.get("text")))
    n_checks = sum(len(v) for v in checks.values())
    removed = [(res["chain"], x) for res in d["results"] for x in res.get("removed_lines") or []]

    nav = [("summary", T("Summary"), None), ("stores", T("Stores"), len(r)), ("products", T("Products"), n_items)]
    if p and (len(p.get("options") or []) > 1 or (pk and len(pk["orders"]) == 2)):
        nav.insert(2, ("plan", T("One cart or two"), None))
    if d["offers"]:
        nav.append(("offers", T("Buy-more deals"), len(d["offers"])))
    if d["deals"]:
        nav.append(("usual", T("Deals for you"), sum(1 for x in d["deals"] if x["promos"]) or len(d["deals"])))
    if removed:
        nav.append(("removed", T("Taken out"), len(removed)))
    if n_checks:
        nav.append(("check", T("Check before ordering"), n_checks))
    out.append("<nav class='tabs'>" + "".join(f"<a href='#{a}'>{t}" + (f"<span class='n'>{n}</span>" if n else "")
                                             + "</a>" for a, t, n in nav) + "</nav>")

    # verdict
    out.append("<section id='summary'>")
    cov_note = ""
    lo_items = d["left_out"]
    n_est = max((x["est_n"] for x in r), default=0)
    if lo_items and n_est:
        ep = (pe or {}).get("pick")
        rows_lo = []
        for x in lo_items:
            have = ", ".join(f"{bdi(L(c))} {plink(c, x['item']['id'], fmt(e['total']))}" for c, e in x["have"])
            nope = ", ".join(f"{bdi(L(c))} ({esc(w)})" for c, w in x["why"].items())
            rows_lo.append(f"<li><b>{bdi(x['item']['name'])}</b> — " + T("sold at {stores}", stores=have)
                           + ("<span class='u'> · " + T("not at {stores}", stores=nope) + "</span>" if nope else "")
                           + "</li>")
        cov_note = ("<div class='note info'>"
                    + T("<b>Compared on your whole list ({n} items).</b> Where a store lacks an item its price is "
                        "<b>estimated</b> from the other stores' prices (marked ~). {k} items are not in every store:",
                        n=len(d['found_any']), k=len(lo_items))
                    + f"<ul style='margin:6px 0 0'>{''.join(rows_lo)}</ul>"
                    + ("<div class='u' style='margin-top:6px'>"
                       + T("Exact, without estimates, on the {n} items every store has: cheapest is {stores} {total}.",
                           n=len(common), stores=' + '.join(bdi(L(o['chain'])) for o in ep['orders']),
                           total=fmt(ep['total'])) + "</div>" if ep else "")
                    + ("<div class='u' style='margin-top:6px'>" + T("{n} found in no store:", n=len(nowhere)) + " "
                       + ", ".join(bdi(it["name"]) for it in nowhere) + "</div>" if nowhere else "") + "</div>")
    elif r and len(common) < n_items:
        cov_note = ("<div class='note warn'>"
                    + T("Totals compare the <b>{n} items every store has</b> ({pct}% of your list). {missing} items are "
                        "missing at one store or more", n=len(common), pct=f"{d['coverage']:.0f}",
                        missing=n_items - len(common))
                    + " — <a href='#products' data-goto='miss'>" + T("see which") + "</a>. "
                    + T("A missing item is never counted as free.") + "</div>")
    if pk:
        nm = " + ".join(bdi(L(o["chain"])) for o in pk["orders"])
        if len(pk["orders"]) == 2:
            what = T("Split the order: {stores}", stores=nm)
            why = (T("<b>{total}</b> incl. both deliveries — <b class='save'>{saves} less</b> than the best single cart "
                     "({stores} {single}).", total=fmt(pk['total']), saves=fmt(p['saves']),
                     stores=' + '.join(bdi(L(o['chain'])) for o in p['single']['orders']),
                     single=fmt(p['single']['total'])) if p["single"] else
                   T("<b>{total}</b> incl. both deliveries — no single store fits your rules.", total=fmt(pk['total'])))
        else:
            what = T("Buy at {stores}", stores=nm)
            alt = next((o for o in p["options"] if o is not pk), None)
            # the comparison is against the cheapest option that is not the pick; when the cheapest option IS a split
            # (cheaper than the pick by less than the minimum saving) say so plainly, never "-1.13 less"
            alt = next((o for o in p["options"] if o is not pk and o["total"] >= pk["total"]), None)
            why = ((T("<b>{total}</b> incl. delivery", total=fmt(pk['total'])) if p.get("fees_known", True)
                    else T("<b>{total}</b> for the products (delivery fee unknown until a delivery time is chosen)",
                           total=fmt(pk['total'])))
                   + (" — " + T("<b class='save'>{saves} less</b> than the next option ({stores})",
                                saves=fmt(alt['total'] - pk['total']),
                                stores=' + '.join(bdi(L(o['chain'])) for o in alt['orders'])) if alt else "") + ".")
            if p["best"] is not pk:
                why += " " + T("Splitting ({stores}) would be {saves} cheaper ({total}), less than your {min} minimum: "
                               "not worth two deliveries.",
                               stores=' + '.join(bdi(L(o['chain'])) for o in p['best']['orders']),
                               saves=fmt(pk['total'] - p['best']['total']), total=fmt(p['best']['total']),
                               min=fmt(p['min_saving']))
        out.append(f"<div class='box verdict'><div class='lead'>{T('Recommendation')}</div><div class='what'>{what}</div>"
                   f"<div class='why'>{why}</div>{cov_note}"
                   f"<div class='btns'>"
                   + (f"<a class='btn' href='#plan'>{T('See what moves and apply it')} ↓</a>"
                      if len(pk['orders']) == 2 else "")
                   + ''.join(btn(o['chain'], 'btn sec' if len(pk['orders']) == 2 else 'btn') for o in pk['orders'])
                   + "</div></div>")
    elif d["winner"]:
        w, second = r[0], r[1]
        out.append(f"<div class='box verdict'><div class='lead'>{T('Cheapest')}</div><div class='what'>{bdi(L(w['chain']))}</div>"
                   f"<div class='why'><b>{fmt(w['rank_total'])}</b> "
                   f"{T('incl. fees') if d['fees_known'] else T('for the products (some fees unknown)')} — "
                   + T("<b class='save'>{saves} less</b> than {store}.", saves=fmt(second['rank_total'] - w['rank_total']),
                       store=bdi(L(second['chain'])))
                   + f"</div>{cov_note}<div class='btns'>{btn(w['chain'])}</div></div>")
    elif len(r) == 1:
        out.append(f"<div class='box verdict plain'><div class='what'>{T('Only {store} was filled', store=bdi(L(r[0]['chain'])))}"
                   f"</div><div class='why'>{T('Nothing to compare.')} <a href='#check'>{T('See what failed')}</a>.</div>"
                   f"<div class='btns'>{btn(r[0]['chain'])}</div></div>")
    elif r:
        out.append(f"<div class='box verdict plain'><div class='lead mute'>{T('No clear winner')}</div>"
                   f"<div class='what'>{T('Too few items in every cart')}</div><div class='why'>"
                   + T("Lowest for the shared items: {store} {total}.", store=bdi(L(r[0]['chain'])),
                       total=fmt(r[0]['rank_total'])) + f"</div>{cov_note}</div>")
    else:
        out.append(f"<div class='box verdict plain'><div class='what'>{T('No cart was filled')}</div>"
                   f"<div class='why'><a href='#check'>{T('See what failed')}</a>.</div></div>")
    if p and not pk:
        out.append("<div class='note bad'>" + T("No buying plan fits:") + " "
                   + esc("; ".join(f"{L(c)}: {w}" for c, w in p["blocked"].items()) or T("fee unknown")) + ".</div>")
    if p and pk:
        for h in p["hints"]:
            out.append(f"<div class='note info'>{bdi(L(h['chain']))}: "
                       + T("add <b>{amount}</b> more and get {what} (worth {gain}) — e.g. one of your usual items.",
                           amount=fmt(h['add']), what=bdi(h['why']), gain=fmt(h['gain'])) + "</div>")
    if d["want"].get("date") and r and d["deliv"].get(r[0]["chain"], {}).get("can") is False:
        b = d["deliver_best"]
        out.append("<div class='note bad'>" + T("{store} cannot deliver on {day}.", store=bdi(L(r[0]['chain'])),
                                                 day=esc(day(d['want']['date']))) + " "
                   + (T("Cheapest that can: <b>{store}</b> {total} (+{diff}).", store=bdi(L(b['chain'])),
                        total=fmt(b['rank_total']), diff=fmt(b['rank_total'] - r[0]['rank_total'])) if b else
                      T("None of the filled carts has a free window that day.")) + "</div>")
    if d["gaps"]:
        out.append(f"<h3 style='margin-top:22px'>{T('Biggest price differences')}</h3><div class='wrap'><table><thead><tr>"
                   f"<th>{T('Product')}</th><th>{T('Cheapest')}</th><th>{T('Most expensive')}</th>"
                   f"<th>{T('Difference')}</th></tr></thead><tbody>")
        for g in d["gaps"]:
            iid = g["item"]["id"]
            cell = lambda c, v, cls: (f"<td class='num'><span class='v{cls}'>{fmt(v)}</span> <span class='u'>"
                                      f"{bdi(L(c))}</span><div class='u'>{plink(c, iid, cost[c][iid]['name'])}"
                                      + (f" · {esc(cost[c][iid]['qty'])}" if cost[c][iid]['qty'] else "")
                                      + (" · " + T("paid {amount}", amount=fmt(cost[c][iid]['raw']))
                                         if cost[c][iid]['raw'] != v else "")
                                      + "</div></td>")
            out.append(f"<tr><td class='prod'>{bdi(g['item']['name'])} <span class='u'>× {esc(g['item'].get('qty'))}"
                       f"{' kg' if g['item'].get('unit') == 'kg' else ''}</span></td>"
                       + cell(g['cheap'][0], g['cheap'][1], ' save') + cell(g['dear'][0], g['dear'][1], '')
                       + f"<td class='num save'>{fmt(g['diff'])}</td></tr>")
        out.append("</tbody></table></div>")
    out.append("</section>")

    # store cards
    if r or len(d["results"]) > len(d["good"]):
        out.append(f"<section id='stores'><h2>{T('Stores')}</h2><div class='sub'>"
                   + ((T("Ranked on your whole list ({n} items); a price a store lacks is estimated from the other stores. "
                         "Delivery included.", n=len(d["found_any"])) if d["fees_known"]
                       else T("Ranked on your whole list ({n} items); a price a store lacks is estimated from the other "
                              "stores. Some delivery fees unknown, so products only.", n=len(d["found_any"])))
                      if r else "") + "</div><div class='cards'>")
        low = r[0]["rank_total"] if r else None
        for i, x in enumerate(r, 1):
            c = x["chain"]
            ex, sim = x["covered"] - x["similar"], x["similar"]
            miss = n_items - x["covered"]
            pe, ps = (ex * 100 // n_items, sim * 100 // n_items) if n_items else (0, 0)
            win = c == d["winner"] or (pk and len(pk["orders"]) == 1 and pk["orders"][0]["chain"] == c)
            diff = (f"<span class='save'>{T('cheapest')}</span>" if i == 1 else f"+{fmt(x['rank_total'] - low)}") if len(r) > 1 else ""
            fr = by[c]
            freefrom = money(fr.get("free_delivery_from"))
            fee = (T("fee unknown") if x["fee"] is None else (T("free delivery") if x["fee"] == 0
                                                               else T("delivery {amount}", amount=fmt(x['fee'])))
                   ) + (" (" + T("free over {amount}", amount=fmt(freefrom)) + ")" if freefrom else "")
            out.append(f"<div class='card{' win' if win else ''}'><div class='top'><span class='nm'>{bdi(L(c))}</span>"
                       f"<span class='rank'>#{i}</span></div><div class='big num'>{fmt(x['rank_total'])}</div>"
                       f"<div class='diff'>{diff}</div>"
                       f"<div class='seg' title='{esc(T('{n} exact', n=ex))}, {esc(T('{n} similar', n=sim))}, "
                       f"{esc(T('{n} missing', n=miss))}'><i class='e' style='width:{pe}%'></i>"
                       f"<i class='s' style='width:{ps}%'></i></div><div class='legend'><span class='dot' "
                       f"style='background:var(--good)'></span>{T('{n} found', n=ex)}"
                       + (f" · <span class='dot' style='background:var(--sim)'></span>{T('{n} similar', n=sim)}" if sim else "")
                       + (f" · <span class='dot' style='background:var(--line)'></span>{T('{n} missing', n=miss)}" if miss else "")
                       + "</div>"
                       + ("<div class='l'>" + T("~{est} estimated for {n} missing items · exact on the {m} shared items: "
                                                "<b>{exact}</b>", est=fmt(x['est_total']), n=x['est_n'], m=len(common),
                                                exact=fmt(x['common_total'])) + "</div>" if x["est_n"] else "")
                       + "<div class='l'>" + T("Whole cart on the site: <b>{total}</b>", total=fmt(x['cart_total_site']))
                       + f"</div><div class='l'>{esc(fee)}" + (" · " + T("min. order {amount}", amount=fmt(money(fr.get('min_order'))))
                                                               if money(fr.get("min_order")) else "") + "</div>"
                       + (f"<div class='l'>{esc(d['deliv'][c]['text'])}</div>" if c in d["deliv"] else "")
                       + "".join("<div class='l'>" + T("site coupon {text} −{amount} (not counted)", text=bdi(cp.get('text')),
                                                         amount=fmt(money(cp.get('amount')))) + "</div>"
                                 for cp in x["discounts"] if isinstance(cp, dict))
                       + btn(c, "btn" if win else "btn sec") + "</div>")
        for res in d["results"]:
            if res.get("status") not in OK:
                out.append(f"<div class='card off'><div class='top'><span class='nm'>{bdi(L(res['chain']))}</span>"
                           f"<span class='rank'>—</span></div><div class='l'>"
                           + T("Not filled: {status}", status=f"<b>{esc(res.get('status'))}</b>") + "</div>"
                           f"<div class='l'>{esc(res.get('message'))}</div>"
                           + ("<div class='l'>" + T("Run <code>shop-login</code>, then /shop again.") + "</div>"
                              if res.get("status") == "needs_login" else "") + "</div>")
        out.append("</div></section>")

    # one cart or two
    if p and pk and "plan" in [a for a, _, _ in nav]:
        split = split_info(d, p)
        title = (T("Split your order and save {amount}", amount=fmt(split["saves"])) if split
                 else T("One cart or two?"))
        out.append(f"<section id='plan'><h2>{title}</h2><div class='sub'>"
                   + T("Each order pays its own delivery (free above the store's threshold) and must reach its minimum "
                       "order. A split is suggested only if it saves at least {amount}.", amount=fmt(p['min_saving']))
                   + "</div>")
        if split:
            out.append(split_html(d, p, split, names, plink, btn))
        elif len(pk["orders"]) == 2:
            # no single cart fits at all, so there is nothing to compare with: the two carts and the button
            out.append("<div class='cards'>")
            for o in pk["orders"]:
                out.append(f"<div class='card win'><div class='top'><span class='nm'>{bdi(L(o['chain']))}</span>"
                           f"<span class='rank'>{T('{n} items', n=len(o['ids']))}</span></div><div class='big num'>"
                           f"{fmt(o['total'])}</div><div class='tags'>"
                           + "".join(f"<span class='tag'>{plink(o['chain'], i, names[i])}</span>" for i in o["ids"])
                           + f"</div>{btn(o['chain'])}</div>")
            out.append("</div>" + apply_box(d.get("run_id")))
        out.append(f"<h3 class='mv'>{T('All options compared')}</h3>")
        top = max(o["total"] for o in p["options"]) or Decimal(1)
        out.append(f"<div class='wrap'><table><thead><tr><th>{T('Option')}</th><th>{T('Total')}</th><th></th>"
                   f"<th>{T('vs best')}</th></tr></thead><tbody>")
        for o in p["options"]:
            on = o is pk
            out.append(f"<tr><td>{' + '.join(bdi(L(x['chain'])) for x in o['orders'])}"
                       + (f" <span class='pill p-good'>{T('recommended')}</span>" if on else "")
                       + "<div class='u'>" + " · ".join(
                           f"{bdi(L(x['chain']))} {T('{n} items', n=len(x['ids']))}, "
                           + (T("fee unknown") if x["fee"] is None else T("free delivery") if x["fee"] == 0
                              else T("delivery {amount}", amount=fmt(x['fee'])) if p.get("fees_known", True)
                              # products-only plan: a known fee is shown but not in the total
                              else T("delivery {amount}, not in the total", amount=fmt(x['fee'])))
                           + (f", {bdi(x['coupon_text'])} −{fmt(x['coupon'])}" if x["coupon"] else "")
                           for x in o["orders"]) + "</div></td>"
                       f"<td class='num v'>{fmt(o['total'])}</td><td style='width:30%'><div class='bar{' pick' if on else ''}'>"
                       f"<i style='width:{int(o['total'] / top * 100)}%'></i></div></td><td class='num'>"
                       f"{'—' if o is p['best'] else '+' + fmt(o['total'] - p['best']['total'])}</td></tr>")
        out.append("</tbody></table></div>")
        rules = []
        if p["avoid"]:
            rules.append(T("you avoid {what}", what="; ".join(
                T("{categories} at {store}", categories=', '.join(T(CATS.get(v, v)).lower() for v in vs), store=L(c))
                for c, vs in p["avoid"].items())))
        if p["coupons"]:
            rules.append(T("your coupons:") + " " + "; ".join(f"{L(c.get('chain'))} {c.get('text') or ''}".strip()
                                                      for c in p["coupons"]))
        if d["want"].get("date"):
            rules.append(T("only stores that deliver {day}", day=day(d['want']['date'])))
        if rules:
            out.append("<div class='sub' style='margin-top:8px'>" + T("Rules used:") + " " + esc(" · ".join(rules)) + "</div>")
        if p.get("pairs_blocked"):
            out.append("<div class='sub'>" + T("Splits not possible:") + " " + "; ".join(
                f"{' + '.join(bdi(L(c)) for c in x['chains'])} ({esc(x['why'])}"
                + (": " + ", ".join(bdi(names.get(i, i)) for i in x["ids"]) if x["ids"] else "") + ")"
                for x in p["pairs_blocked"]) + ".</div>")
        if p["blocked"]:
            out.append("<div class='sub'>" + T("Not possible as a single cart:") + " " + esc("; ".join(
                f"{L(c)} ({w})" for c, w in p["blocked"].items())) + ".</div>")
        out.append("</section>")

    # products
    avoid = (p or {}).get("avoid") or {}
    where = {i: o["chain"] for o in pk["orders"] for i in o["ids"]} if pk and len(pk["orders"]) == 2 else {}
    catv = [it.get("category") or "other" for it in items]
    use_cats = len(set(catv)) > 1
    cnt = {"diff": 0, "miss": 0, "promo": 0, "sim": 0, "common": 0}
    rows = []
    for idx, it in enumerate(items):
        iid, cat = it["id"], it.get("category") or "other"
        vals = [cost[c][iid]["total"] for c in cs if iid in cost[c]]
        lo = min(vals) if vals else None
        gap = (max(vals) - lo) if len(vals) > 1 else Decimal(0)
        q = f"{it.get('qty') or 1} {'kg' if it.get('unit') == 'kg' else ''}".strip()
        diets = it.get("dietary") or []
        diets = [diets] if isinstance(diets, str) else diets
        cells, promo, sim = [], False, False
        for c in cs:
            e = cost[c].get(iid)
            if not e:
                cells.append(f"<td class='miss'>✕ {T('not found')}</td>")
                continue
            best = e["total"] == lo and len(vals) > 1
            pills = ""
            if e["promo"]:
                promo = True
                pills += f"<span class='pill p-promo'>{bdi(e['promo'])}</span>"
            if where.get(iid) == c:
                pills += f"<span class='pill p-good'>✓ {T('buy here')}</span>"
            if cat in avoid.get(c, ()):
                pills += ("<span class='pill p-bad'>" + T("you avoid {category} here", category=esc(T(CATS.get(cat, cat)).lower()))
                          + "</span>")
            if e["match"] == "substitution":
                sim = True
                why = str(e["note"] or "").removeprefix("similar:").strip()
                pills += f"<span class='pill p-sub'>{T('similar')}{': ' + bdi(why) if why else ''}</span>"
            unit = f"{fmt(e['unit'])}{'/kg' if e['kg'] else ''} · " if e["unit"] is not None and e["kg"] else ""
            adj = ("<div class='u'>" + T("paid {amount} for {size}, scaled to the asked size", amount=fmt(e['raw']),
                                         size=bdi(e['size'] or T('its size'))) + "</div>"
                   if e["sf"] else "<div class='u'>" + T("paid {amount} for {weight} kg, priced per kg for the asked weight",
                                                         amount=fmt(e['raw']), weight=e['weight'].normalize()) + "</div>"
                   if e["weight"] and e["raw"] != e["total"] else "")
            cells.append(f"<td class='num{' best' if best else ''}'><span class='v'>{fmt(e['total'])}</span>{adj}"
                         f"<div class='u'>{unit}{plink(c, iid, e['name'])}"
                         + (f" · {esc(e['qty'])}" if e["qty"] else "") + f"</div>{pills}</td>")
        flags = {"diff": gap > 0, "miss": len(vals) < len(cs), "promo": promo, "sim": sim, "common": iid in common}
        for k, v in flags.items():
            cnt[k] += bool(v)
        cheap = [c for c in cs if iid in cost[c] and cost[c][iid]["total"] == lo]
        gap_td = (f"<span class='save'>{fmt(gap)}</span><div class='u'>"
                  + T("cheapest: {stores}", stores=', '.join(bdi(L(c)) for c in cheap)) + "</div>"
                  if gap > 0 else "<span class='u'>—</span>")
        rows.append(f"<tr class='it' data-idx='{idx}' data-gap='{gap}' data-cat='{esc(cat)}' "
                    f"data-catn='{CAT_ORDER.index(cat) if cat in CAT_ORDER else 99:02d}' "
                    f"data-name='{esc(str(it['name']).lower())}' "
                    + " ".join(f"data-{k}='{int(bool(flags[k]))}'" for k in ("miss", "promo", "sim", "common"))
                    + f"><td class='prod'><b>{bdi(it['name'])}</b> <span class='u'>× {esc(q)}</span>"
                    + "".join(f"<span class='pill p-bad'>{esc(str(x).replace('_', ' '))}</span>" for x in diets)
                    + (f"<div class='u'>{esc(T(CATS.get(cat, cat)))}</div>" if use_cats else "")
                    + "</td>" + "".join(cells) + f"<td class='num'>{gap_td}</td></tr>")
    out.append(f"<section id='products'><h2>{T('Product by product')}</h2><div class='sub'>"
               + T("Green = cheapest for that item.") + " "
               + (T("“✓ buy here” = where the split plan buys it.") + " " if where else "")
               + T("“Similar” = other brand or size (the price is scaled to the size you asked for).") + "</div>"
               f"<div class='tools'><input id='psearch' type='search' placeholder='{esc(T('Search a product…'))}'>"
               + "".join(f"<button class='fbtn' data-f='{k}' aria-pressed='{str(k == 'all').lower()}'>{t}"
                         f"<span class='n'>{n}</span></button>" for k, t, n in (
                             ("all", T("All"), n_items), ("diff", T("Price differs"), cnt["diff"]),
                             ("miss", T("Missing somewhere"), cnt["miss"]), ("common", T("In every store"), cnt["common"]),
                             ("promo", T("On promotion"), cnt["promo"]), ("sim", T("Similar items"), cnt["sim"]))
                         if n or k == "all")
               + f"<select id='psort'><option value='list'>{T('List order')}</option><option value='gap'>"
                 f"{T('Biggest difference')}</option><option value='name'>{T('Name')}</option>"
               + (f"<option value='cat'>{T('By category')}</option>" if use_cats else "")
               + "</select>"
               + (f"<select id='pcat'><option value=''>{T('All categories')}</option>" + "".join(
                   f"<option value='{k}'>{esc(T(v))}</option>" for k, v in CATS.items() if k in catv) + "</select>"
                  if use_cats else "")
               + f"<span class='count' id='pcount' data-t='{esc(T('Showing {n} of {total}'))}'></span></div>")
    out.append(f"<div class='wrap' style='max-height:80vh'><table id='prod'><thead><tr><th>{T('Product')}</th>"
               + "".join(f"<th>{bdi(L(c))}</th>" for c in cs) + f"<th>{T('Difference')}</th></tr></thead><tbody>"
               + "".join(f"<tr class='cat' data-cat='{k}'><td colspan='{len(cs) + 2}'>{esc(T(v))}</td></tr>"
                         for k, v in CATS.items() if use_cats and k in catv)
               + "".join(rows) + f"<tr id='noprod' style='display:none'><td colspan='{len(cs) + 2}' class='mute'>"
               f"{T('No product matches.')}</td></tr></tbody>")
    if cs:
        tot = {c: sum((cost[c][i]["total"] for i in common), Decimal(0)) for c in cs}
        allt = {c: (sum((e["total"] for e in cost[c].values()), Decimal(0)), len(cost[c])) for c in cs}
        out.append(f"<tfoot><tr><td>{T('Shared items')} <span class='u'>(" + str(len(common)) + ")</span></td>"
                   + "".join(f"<td class='num'>{fmt(tot[c])}</td>" for c in cs) + "<td></td></tr>"
                   f"<tr><td>{T('All found items')} <span class='u'>({T('different per store')})</span></td>"
                   + "".join(f"<td class='num'>{fmt(allt[c][0])} <span class='u'>{allt[c][1]}/{n_items}</span></td>"
                             for c in cs) + "<td></td></tr></tfoot>")
    out.append("</table></div></section>")

    if d["offers"]:
        out.append(f"<section id='offers'><h2>{T('Deals you reach by buying more')}</h2><div class='sub'>"
                   + T("Not added: the carts hold the quantities you asked for, and all totals use them. Open the "
                       "product to add more.") + " "
                   + T("<span class='pill p-good'>pays less</span> = the bigger quantity costs no more than what the "
                       "cart charges now; <span class='pill p-good'>worth it</span> = you pay a little more but save "
                       "more than you add.") + "</div><div class='wrap'><table><thead><tr>"
                   + "".join(f"<th>{h}</th>" for h in (T("Store"), T("Product"), T("Deal"), T("Take"),
                                                          T("Extra cost"), T("You save")))
                   + "</tr></thead><tbody>")
        for o in d["offers"]:
            u = " kg" if o["kg"] else ""
            extra = (T("free") if not o["extra"] else
                     f"<b class='save'>−{fmt(-o['extra'])}</b> <span class='u'>{T('pay less')}</span>" if o["extra"] < 0 else
                     f"+{fmt(o['extra'])} <span class='u'>{fmt(o['deal_each'])} {T('per kg') if o['kg'] else T('each')}</span>")
            row_style = " style='background:var(--goodbg)'" if o["cheaper"] or o["worth"] else ""
            out.append(f"<tr{row_style}><td>{bdi(L(o['chain']))}</td>"
                       f"<td class='prod'>{thumb(o.get('img'))}{link(o.get('url'), o['name'])}"
                       + (f" <span class='pill p-good'>{T('pays less')}</span>" if o["cheaper"] else
                          f" <span class='pill p-good'>{T('worth it')}</span>" if o["worth"] else "") + "</td><td>"
                       + (f"<span class='pill p-promo'>{bdi(o['text'])}</span>" if o["text"] else "")
                       + f"</td><td class='num'>{o['from_qty']}{u} → <b>{o['to_qty']}{u}</b></td><td class='num'>"
                       + extra + f"</td><td class='num save'>{fmt(o['saves'])}</td></tr>")
        out.append("</tbody></table></div></section>")

    if d["deals"]:
        n_promo = sum(1 for dl in d["deals"] if dl["promos"])
        unchecked = not any(dl["checked"] for dl in d["deals"])
        out.append(f"<section id='usual'><h2>{T('Deals for you')}</h2><div class='sub'>"
                   + T("Products you bought often in the last 6 months (any supermarket), with today's price and "
                       "promotions. Not on this list and not added to any cart: open a product to add it.")
                   + (" " + T("<b>{n} on promotion today.</b>", n=n_promo) if n_promo else "") + "</div>")
        if unchecked:
            out.append("<div class='note info'>" + T("Not priced in this run (your order history was learned during it). "
                                                     "Say <b>“deals for me”</b> to check today's prices and promotions "
                                                     "for these.") + "</div>")
        out.append("<div class='deals'>")
        for dl in d["deals"]:
            it = dl["item"]
            per = {c: (pr, v) for c, pr, v in dl["priced"]}
            lo = min((pr for _, pr, _ in dl["priced"]), default=None)
            nm = it.get("name") or dl["id"]
            pic = (f"<img loading='lazy' referrerpolicy='no-referrer' src='{esc(dl['image'])}' alt='{esc(nm)}'>"
                   if dl["image"] else f"<span class='ph'>{esc((nm or '?')[:1])}</span>")
            first = next((v.get("product_url") for _, (_, v) in per.items() if v.get("product_url")), None)
            meta = []
            if it.get("times"):
                meta.append(T("bought {n}×", n=it['times']))
            if it.get("last"):
                meta.append(T("last {day}", day=esc(day(it["last"]))))
            if it.get("chains"):
                meta.append(T("at {stores}", stores=", ".join(bdi(L(c)) for c in it["chains"])))
            badge = ("<span class='pill p-good'>" + T("−{amount} off", amount=fmt(dl['off'])) + "</span>" if dl["off"] else
                     f"<span class='pill p-promo'>{T('on promotion')}</span>" if dl["promos"] else "")
            rows = []
            for c in [c for c in cs if c in per] + [c for c in per if c not in cs]:
                pr, v = per[c]
                reg = money(v.get("regular_price"))
                was = f" <s class='u'>{fmt(reg)}</s>" if reg and reg > pr else ""
                promo = (f"<div><span class='pill p-promo'>{bdi(v['promo_text'])}</span>"
                         + (" <span class='u'>" + T("until {day}", day=esc(day(v['promo_until']))) + "</span>"
                            if v.get("promo_until") else "")
                         + "</div>") if v.get("promo_text") else ""
                rows.append(f"<li class='{'best' if pr == lo and len(per) > 1 else ''}'><span>{bdi(L(c))}</span>"
                            f"<span class='num'>{link(v.get('product_url'), fmt(pr))}{was}</span>{promo}</li>")
            body = ("<ul>" + "".join(rows) + "</ul>") if rows else (
                "<div class='u'>" + (T("not found today") if dl["checked"] else T("not priced in this run")) + "</div>")
            if re.match(r"https?://", str(first or "")):
                pic = f"<a href='{esc(first)}' target='_blank' rel='noopener'>{pic}</a>"
            out.append(f"<div class='deal{' on' if dl['promos'] else ''}'><div class='pic'>{pic}"
                       f"</div><div class='dn'>{link(first, nm) if first else bdi(nm)} {badge}</div>"
                       f"<div class='u'>{' · '.join(meta)}</div>{body}</div>")
        out.append("</div></section>")

    if removed:
        out.append(f"<section id='removed'><h2>{T('Taken out of your carts before filling')}</h2><div class='sub'>"
                   + T("These were in the carts before this run and are not on the list (or were there in a larger "
                       "quantity). Say “put them back” to restore them.") + "</div><div class='wrap'><table><thead><tr>"
                   + "".join(f"<th>{h}</th>" for h in (T("Store"), T("Product"), T("Quantity"), T("Price then")))
                   + "</tr></thead><tbody>")
        for c, x in removed:
            u = " kg" if x.get("unit") == "kg" else ""
            q = (f"{esc(x.get('qty_before'))}{u} → {esc(x.get('qty'))}{u}" if x.get("qty_before")
                 else f"{esc(x.get('qty') or '')}{u} <span class='u'>{T('removed')}</span>")
            out.append(f"<tr><td>{bdi(L(c))}</td><td class='prod'>{link(x.get('product_url'), x.get('product_name'))}</td>"
                       f"<td class='num'>{q}</td><td class='num'>{fmt(money(x.get('line_total')))}</td></tr>")
        out.append("</tbody></table></div></section>")

    if checks:
        out.append(f"<section id='check'><h2>{T('Check before ordering')}</h2><div class='chk'>")
        order = {"bad": 0, "warn": 1, "info": 2}
        for c in [c for c in cs if c in checks] + [c for c in checks if c not in cs]:
            out.append(f"<div class='box'><h3>{bdi(L(c))}</h3><ul>" + "".join(
                f"<li class='k-{k}'>{h}</li>" for k, h in sorted(checks[c], key=lambda x: order[x[0]])) + "</ul></div>")
        out.append("</div></section>")

    when = " " + T("Delivery windows were read, not reserved: pick one when you check out.") if d["want"].get("date") else ""
    out.append(f"<div class='foot'>{T('The carts are filled and open in your browsers. Nothing was ordered or paid.')}{when}"
               + (f"<div class='btns' style='justify-content:center'>{''.join(btn(c, 'btn sec') for c in cs)}</div>"
                  if cart_url else "") + "</div>")
    out.append(f"</main><script>{JS}</script></body></html>")
    return "".join(out)


def plan_summary(p):
    if not p or not p.get("pick"):
        return None if not p else {"pick": None, "blocked": p["blocked"]}
    o2 = lambda o: {"chain": o["chain"], "item_ids": o["ids"], "subtotal": str(o["subtotal"]), "fee": None if o["fee"] is None else str(o["fee"]),
                    "coupon": str(o["coupon"]), "total": str(o["total"]),
                    "fee_unsure": bool(o.get("fee_guess"))}
    pl = lambda o: {"chains": [x["chain"] for x in o["orders"]], "total": str(o["total"])}
    return {"pick": {"orders": [o2(o) for o in p["pick"]["orders"]], "total": str(p["pick"]["total"])},
            "split": len(p["pick"]["orders"]) == 2, "best_single": pl(p["single"]) if p["single"] else None,
            "cheapest_split": pl(p["best"]) if len(p["best"]["orders"]) == 2 else None,
            "split_saves": str(p["saves"]), "min_saving": str(p["min_saving"]), "fees_known": p["fees_known"],
            "hints": [{"chain": h["chain"], "add": str(h["add"]), "gain": str(h["gain"]), "why": h["why"]}
                      for h in p["hints"]], "blocked": p["blocked"], "avoid": p["avoid"],
            "options": [dict(pl(o), orders=[{"chain": x["chain"], "items": len(x["ids"]), "total": str(x["total"])}
                                            for x in o["orders"]]) for o in p["options"]],
            "pairs_blocked": p.get("pairs_blocked") or []}


def write_split(run_dir, d, report_path):
    """RUN/split.json: the split the page shows, for `fastshop.py split` (removed when the page shows none)."""
    path = os.path.join(run_dir, "split.json")
    ps = d["plan"]
    p = ps if ps and ps.get("pick") else d["plan_exact"]
    pk = (p or {}).get("pick")
    if not pk or len(pk["orders"]) != 2:
        if os.path.exists(path):
            os.remove(path)
        return None
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"created": dt.datetime.now().isoformat(timespec="minutes"), "report": report_path,
                   "saves": str(p["saves"]), "total": str(pk["total"]),
                   "orders": [{"chain": o["chain"], "item_ids": o["ids"], "total": str(o["total"])}
                              for o in pk["orders"]]}, f, ensure_ascii=False, indent=1)
    return path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", nargs="?")
    p.add_argument("--out")
    p.add_argument("--strings", metavar="LANG", help="print the labels not yet translated to LANG (JSON)")
    p.add_argument("--save-strings", nargs=2, metavar=("LANG", "FILE"),
                   help="check and save translated labels (JSON {english: translation})")
    a = p.parse_args()
    if a.strings:
        print(json.dumps(missing_strings(a.strings), ensure_ascii=False, indent=1))
        return 0
    if a.save_strings:
        res = save_strings(*a.save_strings)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 1 if "error" in res else 0
    if not a.run:
        p.error("RUN_JSON is needed")
    with open(a.run, encoding="utf-8") as f:
        run = json.load(f)
    run.setdefault("date", dt.date.today().isoformat())
    global SYMBOL, CENTS
    SYMBOL = run.get("currency_symbol") or userdata.currency_symbol()
    cur = str(run.get("currency") or (userdata.load_profile() or {}).get("currency") or "").upper()
    CENTS = Decimal(1) if cur in NO_CENTS else Decimal("0.01")
    prof = userdata.load_profile() or {}
    load_language(run.get("language") or prof.get("language") or "en", (prof.get("area") or {}).get("country"))
    broken = [{"chain": r.get("chain"), "item_id": ln.get("item_id"), "product_name": ln.get("product_name"),
               "qty": ln.get("qty"), "unit_price": ln.get("unit_price"), "line_total": ln.get("line_total")}
              for r in run.get("results") or [] for ln in r.get("lines") or [] if cartcheck.price_broken(ln)]
    if broken:
        print(json.dumps({"error": "no report: these unit prices cannot explain the line totals, so the comparison "
                                   "would be wrong. Fix the adapter (or the result file), refill, and run again.",
                          "price_broken": broken}, ensure_ascii=False, indent=1))
        return 1
    run_dir = os.path.dirname(os.path.abspath(a.run))
    run_id = os.path.basename(run_dir)
    # only a real run folder (DATA/runs/<id>) can be applied later
    if os.path.basename(os.path.dirname(run_dir)) == "runs" and re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        run["run_id"] = run_id
    d = build(run)
    out = os.path.abspath(a.out) if a.out else os.path.join(
        userdata.data_dir(), "reports", f"shop-{run['date']}-{dt.datetime.now():%H%M}.html")
    runlock.release(os.path.dirname(os.path.abspath(a.run)))   # the carts are final: the next run may use them
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(render(d))
    split_file = write_split(run_dir, d, out) if d["run_id"] else None
    summary = {
        "report": out,
        "split_file": split_file,
        "winner": d["winner"],
        "coverage_pct": str(d["coverage"].quantize(Decimal("1"))),
        "fees_known": d["fees_known"],
        "ranking": [{"chain": x["chain"], "with_fee": str(x["with_fee"]) if x["fee"] is not None else None, "common_total": str(x["common_total"]),
                     "full_total": str(x["full_total"]), "estimated_items": x["est_n"],
                     "estimated_amount": str(x["est_total"]),
                     "fee": None if x["fee"] is None else str(x["fee"]), "found": x["covered"],
                     "similar": x["similar"]} for x in d["ranking"]],
        "plan": plan_summary(d["plan"]),
        "plan_exact_shared_items": plan_summary(d["plan_exact"]),
        "found_nowhere": [it["id"] for it in d["items"] if it["id"] not in d["found_any"]],
        "removed": {r["chain"]: len(r["removed_lines"]) for r in d["results"] if r.get("removed_lines")},
        "top_gaps": [{"item": g["item"]["name"], "cheap": g["cheap"][0], "save": str(g["diff"])} for g in d["gaps"]],
        "deals": [{"item": dl["item"].get("name"), "off": str(dl["off"]) if dl["off"] else None,
                   "promos": [[c, v.get("promo_text"), v.get("product_url")] for c, _, v in dl["promos"]]}
                  for dl in d["deals"] if dl["promos"]],
        "deals_unpriced": [dl["id"] for dl in d["deals"] if not dl["checked"]],
        "delivery": {"date": d["want"].get("date"), "window": d["want"].get("window"),
                     "per_chain": {c: {"can": v["can"], "text": v["text"]} for c, v in d["deliv"].items()},
                     "cheapest_that_delivers": d["deliver_best"]["chain"] if d["deliver_best"] else None},
        "promo_expiring": [{"chain": e["chain"], "product_name": e["name"], "until": e["until"]} for e in d["expiring"]],
        "promo_offers": [{"chain": o["chain"], "item_id": o["item_id"], "product_name": o["name"],
                          "product_code": o["product_code"], "from_qty": str(o["from_qty"]), "to_qty": str(o["to_qty"]),
                          "unit": "kg" if o["kg"] else "unit",
                          "new_total": str(o["new"]), "extra": str(o["extra"]), "saves": str(o["saves"]),
                          "text": o["text"], "pays_less": o["cheaper"], "product_url": o.get("url")}
                         for o in d["offers"]],
        "left_out": [{"item_id": x["item"]["id"], "name": x["item"]["name"],
                      "at": [{"chain": c, "total": str(e["total"]), "url": e["url"]} for c, e in x["have"]],
                      "missing_at": x["why"]} for x in d["left_out"]],
        "review": {c: [x for x in v if x["severity"] != "info"] for c, v in d["issues"].items()},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
