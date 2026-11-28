#!/usr/bin/env python3
"""Cart checks for /shop (stdlib only, Decimal money).

  cartcheck.py review RUN_DIR            -> JSON {chain: [issue, ...]} for RUN_DIR/results/*.json
  cartcheck.py merge FIRST SECOND        -> FIRST with SECOND's lines merged in (second try / review fixes)
  cartcheck.py collect RUN_DIR [options] -> writes RUN_DIR/run.json from items.json, usual.json, results/*.json
  cartcheck.py links RUN_DIR             -> repairs malformed product URLs in results/*.json (raw %, spaces, Hebrew) and
                                            prints {chain: [{item_id, product_name, url}]}: every link, to be opened
  cartcheck.py apply-links RUN_DIR       -> applies RUN_DIR/raw/<chain>.links.json fixes [{old_url, new_url}] to results/

Also imported by report.py: `comparable()` is the one place that turns a chain's cart lines for one list item into a
price for exactly the asked quantity (per kg x asked weight, pack weights, other sizes scaled).

An issue: {"chain", "item_id", "product_name", "product_url", "kind", "severity": "fix" | "check" | "info",
           "text", "action": {"do": "set_qty", "qty": "1"} | {"do": "remove"} | {"do": "verify", "what": "..."} | null}
"fix" = the cart is wrong and the review agent should change it; "check" = look on the site and fix if wrong;
"info" = shown in the report only.
"""
import argparse
import glob
import json
import os
import re
import statistics
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import userdata  # noqa: E402

C = Decimal("0.01")


def T(s, **kw):
    """Review texts are English templates; report.py swaps this for its translator (same templates)."""
    return s.format(**kw) if kw else s
# words that prove a dietary tag on a product name, in several languages (lowercase match)
DIET_WORDS = {"gluten_free": ("gluten free", "gluten-free", "glutenfree", "sin gluten", "sans gluten", "glutenfrei",
                              "senza glutine", "sem glúten", "glutenvrij", "ללא גלוטן", "גלוטן פרי"),
              "lactose_free": ("lactose free", "lactose-free", "sin lactosa", "sans lactose", "laktosefrei",
                               "senza lattosio", "sem lactose", "lactosevrij", "ללא לקטוז"),
              "sugar_free": ("sugar free", "sugar-free", "no added sugar", "sin azúcar", "sans sucre", "zuckerfrei",
                             "senza zucchero", "sem açúcar", "suikervrij", "ללא סוכר", "ללא תוספת סוכר"),
              "vegan": ("vegan", "vegano", "végétalien", "vegana", "veganistisch", "טבעוני")}
# short forms stores print on receipts and shelf names, matched only as whole words
DIET_SHORT = {"gluten_free": re.compile(r'(?<!\w)(?:לל["״\']ג|ללג)(?!\w)')}


def has_claim(name, tag):
    """True when a product name states the dietary claim (or the tag has no known words to look for)."""
    words = DIET_WORDS.get(tag)
    if not words:
        return True
    n = str(name or "").lower()
    return any(w in n for w in words) or bool(tag in DIET_SHORT and DIET_SHORT[tag].search(n))


def money(s):
    """A number from a price or quantity text in any common format: '12.90', '12,90 €', '1.234,56 €', '$1,234.56',
    '$ 1.250' (Uruguay, Spain: 1250), '2 for 5' -> Decimal, else None."""
    if s is None:
        return None
    if isinstance(s, (int, float, Decimal)):
        return Decimal(str(s))
    raw = str(s)
    t = re.sub(r"[^\d.,\-]", "", raw.split("(")[0]) or re.sub(r"[^\d.,\-]", "", raw)
    if not t:
        return None
    if "," in t and "." in t:
        # both marks: the last one is the decimal mark ('1.234,56' or '1,234.56')
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".") if re.search(r",\d{1,2}$", t) else t.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", t) and (t.count(".") > 1 or (
            re.search(r"[^\d\s.,\-]", raw) and userdata.decimal_comma())):
        t = t.replace(".", "")          # '$ 1.250' where the dot groups thousands (a price, not '0.500' kg)
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


NUM = r"(\d+(?:[.,]\d+)?)"
G_UNITS = r"(?:g|gr|grs|gram|grams|gramm|grammes?|gramos?|grammi|ג(?:רם|ר|')?)"
KG_UNITS = r"(?:kg|kgs|kilo|kilos|kilogram(?:s|me|mes|o|os)?|ק\"ג|קג|קילו(?:גרם)?)"
LB, OZ = Decimal("0.45359237"), Decimal("0.028349523125")


def _num(t):
    return Decimal(t.replace(",", "."))


def kg_of(size):
    """Weight in kg from a size text, any common language: '3.8 kg', 'approx. 460 g', '1,5 kg', '8×150 g',
    '2 lb', '12 oz', 'כ-3.1 ק"ג', 'כ-460 גרם' -> Decimal, else None."""
    s = str(size or "").replace("״", '"').replace("׳", "'")
    m = re.search(NUM + r"\s*[x×*]\s*" + NUM + r"\s*" + G_UNITS + r"(?![^\W\d_])", s, re.I)
    if m:
        return (_num(m.group(1)) * _num(m.group(2)) / 1000).quantize(Decimal("0.001"))
    m = re.search(NUM + r"\s*" + KG_UNITS + r"(?![^\W\d_])", s, re.I)
    if m:
        return _num(m.group(1))
    m = re.search(NUM + r"\s*" + G_UNITS + r"(?![^\W\d_])", s, re.I)
    if m:
        return (_num(m.group(1)) / 1000).quantize(Decimal("0.001"))
    m = re.search(NUM + r"\s*(?:lb|lbs|pounds?)(?![^\W\d_])", s, re.I)
    if m:
        return (_num(m.group(1)) * LB).quantize(Decimal("0.001"))
    m = re.search(NUM + r"\s*(?:oz|ounces?)(?![^\W\d_])", s, re.I)
    if m:
        return (_num(m.group(1)) * OZ).quantize(Decimal("0.001"))
    return None


def line_kg(ln):
    """Weight bought on one cart line, in kg, or None when unknown."""
    q = money(ln.get("qty"))
    if q is None:
        return None
    if ln.get("unit") == "kg":
        return q
    pk = money(ln.get("pack_kg")) if ln.get("pack_kg") is not None else kg_of(ln.get("size"))
    return (q * pk) if pk else None


def price_broken(ln):
    """True when the unit price cannot explain what the cart charges: comparing with it would be wrong.
    Paying more than twice price x quantity has no honest reason; paying under 40% needs a promotion."""
    up, q, lt = money(ln.get("unit_price")), money(ln.get("qty")), money(ln.get("line_total"))
    if up and q and lt == 0 and not re.search(r"\d\s*\+\s*\d|free|חינם|מתנה", str(ln.get("promo_text") or ""), re.I):
        return True                     # in the cart at 0.00: out of stock, or a price that was not read
    if not (up and q and lt) or re.search(r"kg|kilo|/\s*lb|per lb|ק\"ג|קג", str(ln.get("unit_price") or ""), re.I):
        return False
    exp = up * q
    promo = ln.get("promo_text") or ln.get("promo_deal")
    return lt > exp * 2 + Decimal("0.5") or (not promo and lt < exp * Decimal("0.4") - Decimal("0.5"))


def per_kg_price(ln):
    """A per-kg unit price only when the line is sold by kg (else unit_price is per pack)."""
    if ln.get("unit") == "kg":
        return money(ln.get("unit_price"))
    return None


def comparable(item, lines):
    """Price of `lines` (one chain, one list item) for exactly the asked quantity; (total, info) or (None, info).

    info: {"raw": what the cart charges, "weight": kg bought or None, "sf": size factor used or None}
    """
    raw = sum((money(ln.get("line_total")) or Decimal(0) for ln in lines), Decimal(0))
    info = {"raw": raw, "weight": None, "sf": None}
    if not lines:
        return None, info
    want = money(item.get("qty")) or Decimal(1)
    if item.get("unit") == "kg":
        if len(lines) == 1 and per_kg_price(lines[0]) is not None and lines[0].get("unit") == "kg":
            q, lt = money(lines[0].get("qty")), money(lines[0].get("line_total"))
            info["weight"] = q
            # what the cart charges per kg (a per-kg promotion lowers line_total, not unit_price)
            per_kg = (lt / q) if q and lt else per_kg_price(lines[0])
            return (per_kg * want).quantize(C, ROUND_HALF_UP), info
        ws = [line_kg(ln) for ln in lines]
        if all(w for w in ws):
            w = sum(ws, Decimal(0))
            info["weight"] = w
            return (raw / w * want).quantize(C, ROUND_HALF_UP), info
    total = Decimal(0)
    for ln in lines:
        lt = money(ln.get("line_total")) or Decimal(0)
        sf = money(ln.get("size_factor")) if ln.get("match") == "substitution" else None
        sf = sf if sf and Decimal("0.2") <= sf <= Decimal("5") and sf != 1 else None
        info["sf"] = info["sf"] or sf
        total += (lt * sf).quantize(C) if sf else lt
    return total, info


def by_item(result):
    out = {}
    for ln in result.get("lines") or []:
        if ln.get("item_id"):
            out.setdefault(ln["item_id"], []).append(ln)
    return out


def review(items, results):
    """Issues per chain. Cross-chain price outliers need the other carts, so all results go in together."""
    items_by = {it["id"]: it for it in items}
    good = [r for r in results if r.get("status") in ("ok", "partial")]
    per = {r["chain"]: by_item(r) for r in good}
    comp = {c: {i: comparable(items_by[i], ls)[0] for i, ls in m.items() if i in items_by} for c, m in per.items()}
    issues = {r["chain"]: [] for r in good}

    def add(c, ln, iid, kind, sev, text, action=None):
        issues[c].append({"chain": c, "item_id": iid, "product_name": (ln or {}).get("product_name"),
                          "product_url": (ln or {}).get("product_url"), "kind": kind, "severity": sev,
                          "text": text, "action": action})

    for r in good:
        c = r["chain"]
        nolink = 0
        for iid, lines in per[c].items():
            it = items_by.get(iid)
            if not it:
                continue
            want = money(it.get("qty")) or Decimal(1)
            ln0 = lines[0]
            nolink += sum(1 for ln in lines if not re.match(r"https?://", str(ln.get("product_url") or "")))
            # quantity against the asked quantity
            if it.get("unit") == "kg":
                ws = [line_kg(ln) for ln in lines]
                if not all(ws):
                    add(c, ln0, iid, "pack_weight_unknown", "check",
                        T("asked {want} kg; the cart has {qty} {unit} but the pack weight was not read", want=want,
                          qty=ln0.get('qty'), unit=ln0.get('unit')),
                        {"do": "verify", "what": "read the pack weight (net weight / contents) on the product page, set "
                                                 "pack_kg and the number of packs closest to the asked weight"})
                else:
                    w = sum(ws, Decimal(0))
                    ratio = w / want
                    packs = len(lines) == 1 and ln0.get("unit") != "kg"
                    if packs:
                        pk = ws[0] / money(ln0.get("qty"))
                        best = max(1, min(range(1, 50), key=lambda n: (abs(n * pk - want), n)))
                        if best != money(ln0.get("qty")) and abs(best * pk - want) < abs(w - want):
                            add(c, ln0, iid, "qty_vs_weight", "fix",
                                T("asked {want} kg; {qty} packs of about {pack} kg = {total} kg. {best} pack(s) = "
                                  "{best_kg} kg is closer", want=want, qty=ln0.get('qty'), pack=pk.normalize(),
                                  total=w.normalize(), best=best, best_kg=(best * pk).normalize()),
                                {"do": "set_qty", "qty": str(best)})
                    elif ratio > Decimal("1.25") or ratio < Decimal("0.8"):
                        add(c, ln0, iid, "qty_vs_weight", "check",
                            T("asked {want} kg; the cart has {total} kg", want=want, total=w.normalize()),
                            {"do": "verify", "what": "weight"})
            else:
                q = sum((money(ln.get("qty")) or 0 for ln in lines), Decimal(0))
                sfs = [money(ln.get("size_factor")) for ln in lines if ln.get("size_factor")]
                if q != want and not sfs and not any(ln.get("pack_equiv") for ln in lines):
                    add(c, ln0, iid, "qty", "check", T("asked {want}, the cart has {qty}", want=want, qty=q.normalize()),
                        {"do": "verify", "what": "quantity"})
            for ln in lines:
                sf = money(ln.get("size_factor"))
                if sf and it.get("unit") != "kg" and not (Decimal("0.7") <= sf <= Decimal("1.43")):
                    add(c, ln, iid, "size_far", "check",
                        T("size {size} is far from the asked {asked} (factor {factor})", size=ln.get('size'),
                          asked=it.get('size'), factor=sf), {"do": "verify", "what": "nearer size"})
                # line arithmetic
                up, q, lt = money(ln.get("unit_price")), money(ln.get("qty")), money(ln.get("line_total"))
                if price_broken(ln):
                    add(c, ln, iid, "price_broken", "block",
                        T("{qty} × {price} = {expected}, but the line shows {total}", qty=q.normalize(), price=up,
                          expected=(up * q).quantize(C), total=lt),
                        {"do": "verify", "what": "the unit price is wrong: fix the adapter or the result file"})
                    continue
                if (up and q and lt is not None and not ln.get("promo_text") and not ln.get("promo_deal")
                        and not re.search(r"kg|kilo|/\s*lb|per lb|ק\"ג|קג", str(ln.get("unit_price") or ""), re.I)):
                    exp = (up * q).quantize(C)
                    if abs(exp - lt) > max(Decimal("0.5"), exp * Decimal("0.03")):
                        add(c, ln, iid, "price_mismatch", "check",
                            T("{qty} × {price} = {expected}, but the line shows {total}", qty=q.normalize(), price=up,
                              expected=exp, total=lt),
                            {"do": "verify", "what": "line price and quantity"})
                # dietary
                for dtag in it.get("dietary") or []:
                    same_product = it.get("barcode") and str(ln.get("barcode") or "") == str(it["barcode"])
                    if not (same_product or ln.get("diet_confirmed") or has_claim(ln.get("product_name"), dtag)):
                        add(c, ln, iid, "dietary", "check",
                            T("asked {diet}; the name does not say so", diet=dtag.replace('_', ' ')),
                            {"do": "verify", "what": f"the label says {dtag.replace('_', ' ')}; if not, remove it"})
                note = str(ln.get("note") or "").lower()
                if re.search(r"not confirmed|not shown|may not|unconfirmed|not sure", note):
                    add(c, ln, iid, "unsure", "check", T("agent note: {note}", note=ln.get('note')),
                        {"do": "verify", "what": note})
            if len(lines) > 1 and it.get("unit") != "kg":
                add(c, ln0, iid, "several_lines", "info", T("bought as {n} cart lines", n=len(lines)), None)
        # cart-level reconciliation: the lines must explain the site's total and the cart's item counter
        try:
            allv = list(r.get("lines") or []) + list(r.get("preexisting_lines") or [])
            ssum = sum((money(x.get("line_total")) or Decimal(0) for x in allv), Decimal(0))
            site = money(r.get("cart_total_site"))
            fee = money(r.get("delivery_fee")) or Decimal(0)
            disc = sum((money(d.get("amount")) or Decimal(0) for d in (r.get("cart_discounts") or [])), Decimal(0))
            if site is not None and allv:
                tol = max(Decimal("1.5"), site * Decimal("0.01"))
                cands = [ssum + fee, ssum + fee - disc, ssum, ssum - disc]
                if all(abs(x - site) > tol for x in cands):
                    issues[c].append({"chain": c, "item_id": None, "product_name": None, "product_url": None,
                                      "kind": "cart_total_mismatch", "severity": "fix",
                                      "text": T("the cart lines add up to {sum} (+ fee {fee}) but the site total is {site}: "
                                                "the cart holds lines that were not read, or the total is stale",
                                                sum=ssum.quantize(C), fee=fee, site=site),
                                      "action": {"do": "verify", "what": "reload the cart page, read EVERY line (scroll the "
                                                 "cart list to its end), remove lines not on the list, re-read the total"}})
            cnt = money(r.get("cart_item_count"))
            if cnt is not None and int(cnt) != len(allv):
                issues[c].append({"chain": c, "item_id": None, "product_name": None, "product_url": None,
                                  "kind": "cart_count_mismatch", "severity": "fix",
                                  "text": T("the site's cart counter says {cnt} but {n} lines were read", cnt=int(cnt), n=len(allv)),
                                  "action": {"do": "verify", "what": "reload the cart page and read every line"}})
            if r.get("preexisting_lines") and r.get("cart_mode") == "clean":
                issues[c].append({"chain": c, "item_id": None, "product_name": None, "product_url": None,
                                  "kind": "leftover_lines", "severity": "fix",
                                  "text": T("{n} cart lines are not on the list", n=len(r["preexisting_lines"])),
                                  "action": {"do": "verify", "what": "remove them (CART: clean), then re-read the cart"}})
        except Exception:
            pass
        if nolink:
            issues[c].append({"chain": c, "item_id": None, "product_name": None, "product_url": None,
                              "kind": "no_link", "severity": "info", "text": T("{n} lines have no product link", n=nolink),
                              "action": None})
    # cross-chain outliers: much pricier than the others for the same asked quantity
    for iid, it in items_by.items():
        vals = {c: v for c, m in comp.items() for i, v in m.items() if i == iid and v is not None}
        if len(vals) < 2:
            continue
        for c, v in vals.items():
            others = [x for k, x in vals.items() if k != c]
            med = Decimal(str(statistics.median(others)))
            if med > 0 and v > med * Decimal("1.6") and v - med > Decimal("8"):
                ln = per[c][iid][0]
                add(c, ln, iid, "outlier", "check",
                    T("{price} for the asked {qty} vs about {typical} elsewhere: check the product, pack size and "
                      "quantity", price=v, qty=f"{it.get('qty')} {'kg' if it.get('unit') == 'kg' else ''}".strip(),
                      typical=med.quantize(C)),
                    {"do": "verify", "what": "product, pack size and quantity"})
    return issues


def fix_url(u):
    """A URL that browsers and Cloudflare accept: every unsafe char percent-encoded, a raw % (e.g. "22%") as %25,
    already-valid %XX kept. Same URL back when it was fine."""
    from urllib.parse import quote
    if not isinstance(u, str) or not re.match(r"https?://", u):
        return u
    u = u.strip()
    u = re.sub(r"%(?![0-9A-Fa-f]{2})", "%25", u)  # a % that does not start an escape
    return quote(u, safe="%:/?#[]@!$&'()*+,;=~._-")


def link_report(results, write_dir=None):
    """Repair every product_url (in lines, checks, removed_lines); returns (links per chain, repaired count)."""
    links, n = {}, 0
    for r in results:
        seen = set()
        for key in ("lines", "checks", "removed_lines", "preexisting_lines"):
            for ln in r.get(key) or []:
                u = ln.get("product_url")
                nu = fix_url(u)
                if nu != u:
                    ln["product_url"] = nu
                    n += 1
                if isinstance(nu, str) and re.match(r"https?://", nu) and nu not in seen and key in ("lines", "checks"):
                    seen.add(nu)
                    links.setdefault(r["chain"], []).append({"item_id": ln.get("item_id"), "product_name": ln.get("product_name"),
                                                             "url": nu, "kind": key})
    return links, n


def apply_links(results, fixes):
    n = 0
    m = {x["old_url"]: x["new_url"] for x in fixes if x.get("old_url") and x.get("new_url")}
    for r in results:
        for key in ("lines", "checks", "removed_lines", "preexisting_lines"):
            for ln in r.get(key) or []:
                if ln.get("product_url") in m:
                    ln["product_url"] = m[ln["product_url"]]
                    n += 1
    return n


def merge(first, second):
    """second (second try / review) into first: its lines replace first's lines for the same item_id."""
    out = dict(first)
    new = by_item(second)
    out["lines"] = [ln for ln in first.get("lines") or [] if ln.get("item_id") not in new] + list(second.get("lines") or [])
    have = {ln.get("item_id") for ln in out["lines"]}
    miss = {m.get("item_id"): m for m in (first.get("missing") or []) if m.get("item_id") not in have}
    for m in second.get("missing") or []:
        if m.get("item_id") not in have:
            miss[m.get("item_id")] = m
    out["missing"] = list(miss.values())
    for k in ("cart_total_site", "delivery_fee", "min_order", "free_delivery_from", "delivery_fee_base", "cart_url"):
        if second.get(k) is not None:
            out[k] = second[k]
    out["removed_lines"] = (first.get("removed_lines") or []) + (second.get("removed_lines") or [])
    if second.get("review"):
        out["review"] = (first.get("review") or []) + second["review"]
    if second.get("checks"):  # a deals run: its prices replace the first's for the same usual item
        ids = {c.get("item_id") for c in second["checks"]}
        out["checks"] = [c for c in first.get("checks") or [] if c.get("item_id") not in ids] + second["checks"]
    if first.get("delivery") or second.get("delivery"):
        out["delivery"] = first.get("delivery") or second.get("delivery")
    return out


def chain_names(_plugin_dir=None):
    """{key: {"name", "name_en"}} from the user's chain registry (DATA/chains/*.md)."""
    return userdata.chain_labels()


def load(p, default=None):
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("review")
    a.add_argument("run")
    a.add_argument("--chain")
    b = sub.add_parser("merge")
    b.add_argument("first")
    b.add_argument("second")
    b.add_argument("--write", action="store_true", help="write the merged result back to FIRST")
    sub.add_parser("links").add_argument("run")
    sub.add_parser("apply-links").add_argument("run")
    c = sub.add_parser("collect")
    c.add_argument("run")
    c.add_argument("--source")
    c.add_argument("--delivery", default='{"date": null, "window": "any", "mode": "check"}')
    c.add_argument("--coupons", default="[]")
    c.add_argument("--avoid", default="{}")
    c.add_argument("--price-flags", default="[]")
    c.add_argument("--split-min", default="15")
    x = ap.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))
    plugin = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    if x.cmd == "merge":
        m = merge(load(x.first), load(x.second))
        if x.write:
            with open(x.first, "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=1)
        print(json.dumps(m, ensure_ascii=False, indent=1))
        return
    items = load(os.path.join(x.run, "items.json"), [])
    results = [load(f) for f in sorted(glob.glob(os.path.join(x.run, "results", "*.json")))]
    results = [r for r in results if isinstance(r, dict) and r.get("chain")]
    if x.cmd in ("links", "apply-links"):
        files = sorted(glob.glob(os.path.join(x.run, "results", "*.json")))
        data = {fp: load(fp) for fp in files}
        data = {fp: d for fp, d in data.items() if isinstance(d, dict) and d.get("chain")}
        rs = list(data.values())
        if x.cmd == "links":
            links, n = link_report(rs)
            out = {"repaired": n, "links": links}
        else:
            n = 0
            for r in rs:
                fx = load(os.path.join(x.run, "raw", f"{r['chain']}.links.json"), [])
                n += apply_links([r], fx.get("fixes", []) if isinstance(fx, dict) else fx)
            out = {"applied": n}
        for fp, d in data.items():
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    if x.cmd == "review":
        iss = review(items, results)
        if x.chain:
            iss = {x.chain: iss.get(x.chain, [])}
        print(json.dumps(iss, ensure_ascii=False, indent=1))
        return
    run = {"date": os.path.basename(os.path.abspath(x.run))[:8], "delivery": json.loads(x.delivery), "items": items,
           "chains": {k: v for k, v in chain_names(plugin).items() if k in {r["chain"] for r in results}},
           "results": results, "source_chain": x.source, "usual": load(os.path.join(x.run, "usual.json"), []),
           "price_flags": json.loads(x.price_flags), "coupons": json.loads(x.coupons), "avoid": json.loads(x.avoid),
           "split_min_saving": x.split_min,
           "currency_symbol": userdata.currency_symbol(), "currency": (userdata.load_profile() or {}).get("currency"),
           "language": (userdata.load_profile() or {}).get("language")}
    d = run["date"]
    if re.match(r"\d{8}$", d):
        run["date"] = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    out = os.path.join(x.run, "run.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(run, f, ensure_ascii=False, indent=1)
    print(out)


if __name__ == "__main__":
    sys.exit(main())
