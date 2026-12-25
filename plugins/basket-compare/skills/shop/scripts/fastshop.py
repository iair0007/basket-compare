#!/usr/bin/env python3
"""fastshop: fill carts with store adapters (no browsing agent), in parallel, and remember the choices.

    fastshop.py search RUN --chains a,b        search every list item (items.json + usual.json) at every chain,
                                               auto-pick what is certain (same barcode, remembered pick), write
                                               RUN/cands/<chain>.json, RUN/match/auto.json and RUN/match/todo.md
    fastshop.py lock RUN --chains a,b          claim the chains' carts for this run (search and fill do this too):
                                               a second run on the same carts stops instead of mixing its changes in
    fastshop.py release RUN                    give the carts back (the report does this itself); --force on any
                                               command takes over carts another run holds
    fastshop.py research RUN                   run the extra searches asked in RUN/match/picks.json
                                               ({"search": "words"}), then rewrite todo.md for those
    fastshop.py fill RUN --chains a,b --cart clean|keep [--delivery JSON]
                                               turn picks into cart changes (quantities by the script), apply them,
                                               read every cart back and write RUN/results/<chain>.json
                                               (the same shape as the fill-cart agent's result)
                                               --dry-run: print the cart changes only
    fastshop.py split RUN [--dry-run]          apply the split the report recommends (RUN/split.json) to the two carts:
                                               add what a cart lacks, read it back, and only then remove from the
                                               other cart the items that really arrived. --dry-run: print only
    fastshop.py slots RUN --chains a --delivery JSON   read the delivery windows again into the chains' results
    fastshop.py fix RUN                        apply the `set_qty` / `remove` fixes from `cartcheck.py review` at
                                               chains filled by adapters, then rewrite their results
    fastshop.py remember RUN                   save the products chosen in RUN/results/*.json as picks for next
                                               time (DATA/picks.json); `fill` does this itself

Picks file (written by Claude from todo.md): {"<item_id>": {"<chain>": PICK}}, PICK =
    "b"                                         option b, match "equivalent"
    (a dietary item whose chosen product does not state the claim in its name needs
     "diet_confirmed": "where the store states it", else the item is left out)
    {"pick": "b", "match": "exact|equivalent|substitution", "note": "similar: ...", "qty": "2"}
    {"missing": "not found|out of stock|dietary not available|substitution not allowed", "note": "..."}
    {"search": "other words"}                   search again (then `research`)
Money with Decimal only. Stdlib only.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import string
import sys
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import userdata  # noqa: E402
import runlock  # noqa: E402
import storeapi  # noqa: E402
from cartcheck import has_claim, kg_of, money  # noqa: E402

C2 = Decimal("0.01")
LETTERS = string.ascii_lowercase
SHOW = 12            # options per item and store shown to the picker


# ---------- files ----------

def load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(p, obj):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def picks_path():
    return os.path.join(userdata.data_dir(), "picks.json")


def run_items(run):
    items = [clean_barcode(it) for it in load(os.path.join(run, "items.json"), []) or []]
    usual = load(os.path.join(run, "usual.json"), []) or []
    for u in usual:
        u = clean_barcode(dict(u))
        u["check"] = True
        u.setdefault("qty", "1")
        u.setdefault("unit", "unit")
        items.append(u)
    return items


# ---------- memory of chosen products ----------

def norm_text(s):
    s = str(s or "").lower().replace("״", '"').replace("׳", "'")
    s = re.sub(r"[^\w%.\"' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def valid_barcode(b):
    """A real product barcode (EAN-8 / UPC-A / EAN-13 / GTIN-14): 8-14 digits. Stores also print short PLU codes for
    loose produce ("134" = bananas) and their own product ids; those are not barcodes and match other products."""
    b = str(b or "").strip()
    return b if re.fullmatch(r"\d{8,14}", b) and len(set(b)) > 1 else ""


def clean_barcode(obj):
    """Drop a barcode that is not one (in place); returns obj."""
    if isinstance(obj, dict) and "barcode" in obj:
        obj["barcode"] = valid_barcode(obj.get("barcode")) or None
    return obj


def item_key(it):
    if it.get("barcode"):
        return "bc:" + str(it["barcode"])
    return "|".join(norm_text(it.get(k)) for k in ("name", "brand", "size"))


def memory():
    """The remembered picks, without fake barcodes an older version stored (a produce code like "134" sent to
    another store as a barcode returned unrelated products)."""
    mem = load(picks_path(), {"items": {}}) or {"items": {}}
    for e in mem.setdefault("items", {}).values():
        e["barcodes"] = [b for b in e.get("barcodes") or [] if valid_barcode(b)]
        for rec in (e.get("chains") or {}).values():
            clean_barcode(rec)
    return mem


def remember_lines(mem, items_by_id, chain, lines, when):
    for ln in lines:
        it = items_by_id.get(ln.get("item_id"))
        if not it or not ln.get("product_code"):
            continue
        e = mem["items"].setdefault(item_key(it), {"name": it.get("name"), "barcodes": [], "chains": {}})
        rec = {"id": str(ln["product_code"]), "name": ln.get("product_name"),
               "barcode": valid_barcode(ln.get("barcode")) or None, "match": ln.get("match") or "equivalent",
               "size": ln.get("size"), "when": when}
        # e.g. "12 yogurt cups" bought as 12 single cups for 1 asked pack: keep that ratio for next time
        iq, lq = money(it.get("qty")), money(ln.get("qty"))
        if it.get("unit") != "kg" and ln.get("unit") == "unit" and iq and lq and lq != iq:
            rec["qty_ratio"] = str((lq / iq).normalize())
        e["chains"][chain] = rec
        bc = valid_barcode(ln.get("barcode"))
        if bc and ln.get("match") in ("exact", "equivalent") and bc not in e["barcodes"]:
            e["barcodes"].append(bc)


# ---------- facts about the asked product ----------

DIETARY_STRICT = ("gluten_free", "lactose_free")     # health: never replaced by a product that does not state them
PACK_COUNT_RE = re.compile(r"(\d+)\s*(?:יח|יחידות|גביעים|units?\b|pack\b|pcs\b|pk\b|st\b|uds\b)", re.I)


def net_kg_of(p):
    return money(p.get("net_kg")) if p.get("net_kg") not in (None, "") else kg_of(p.get("size"))


def pack_count(it):
    for v in (it.get("size"), it.get("name")):
        m = PACK_COUNT_RE.search(str(v or ""))
        if m and int(m.group(1)) > 1:
            return int(m.group(1))
    return None


def enrich_items(items, cands_by_chain):
    """What the list does not say but some store does. A product with the item's own barcode is the asked product:
    a dietary claim in its name (or in the list's name) makes the item dietary at EVERY store, and for an item asked
    as a pack of N its net weight is the amount to buy where only other packings are sold. Changes `items`;
    returns True when something was added."""
    changed = False
    for it in items:
        bc = str(it.get("barcode") or "")
        same = [p for per in cands_by_chain.values() for p in per.get(it["id"], [])
                if bc and str(p.get("barcode") or "") == bc]
        names = [it.get("name")] + [p.get("name") for p in same]
        for tag in DIETARY_STRICT:
            if tag not in (it.get("dietary") or []) and any(has_claim(n, tag) for n in names):
                it["dietary"] = list(it.get("dietary") or []) + [tag]
                changed = True
        if it.get("unit") != "kg" and not it.get("pack_total_kg") and pack_count(it):
            kgs = [k for k in (net_kg_of(p) for p in same if p.get("sold_by") != "kg") if k]
            if kgs:
                it["pack_total_kg"] = str(kgs[0].normalize())
                changed = True
    return changed


def save_items(run, items):
    """Write the enriched facts back into items.json (usual.json entries stay as they are)."""
    path = os.path.join(run, "items.json")
    stored = load(path, None)
    if not stored:
        return
    by_id = {it["id"]: it for it in items}
    for it in stored:
        for k in ("dietary", "pack_total_kg"):
            v = by_id.get(it.get("id"), {}).get(k)
            if v:
                it[k] = v
    save(path, stored)


def diet_ok(it, p, pick=None):
    """False when the item has a strict dietary need that nothing shows this product meets."""
    need = [t for t in it.get("dietary") or [] if t in DIETARY_STRICT]
    if not need or (pick or {}).get("diet_confirmed"):
        return True
    if it.get("barcode") and str(p.get("barcode") or "") == str(it["barcode"]):
        return True
    return all(has_claim(p.get("name"), t) for t in need)


def packs_for_amount(it, p):
    """The one rule for multipacks: asked "N cups" as one pack and the store sells smaller packings: buy the same
    total net weight (not the same count). Returns (count, bought kg) or None when the rule does not apply."""
    total, one = money(it.get("pack_total_kg")), net_kg_of(p)
    if it.get("unit") == "kg" or p.get("sold_by") == "kg" or not total or not one or one >= total * Decimal("0.6"):
        return None
    asked, offered = pack_count(it), pack_count({"name": p.get("name"), "size": p.get("size")})
    # only for smaller packings: a product that says its count must hold fewer pieces; one that says none must weigh
    # about one piece (never a lighter pack with as many pieces, e.g. 8 small pitas)
    if offered:
        if asked and offered >= asked:
            return None
    elif asked and one > total / asked * 2:
        return None
    want = total * (money(it.get("qty")) or Decimal(1))
    n = max(Decimal(1), (want / one).quantize(Decimal(1), ROUND_HALF_UP))
    return n, n * one


# ---------- search ----------

def text_query(it):
    parts = [it.get("name") or ""]
    for k in ("brand", "size"):
        v = it.get(k)
        if v and norm_text(v) not in norm_text(parts[0]):
            parts.append(str(v))
    return " ".join(p for p in parts if p).strip()


def memory_queries(chain, items, mem):
    """Phase 1: the product remembered at this chain, and known barcodes (cheap, usually decisive)."""
    qs, seen = [], set()
    for it in items:
        e = mem["items"].get(item_key(it)) or {}
        m = (e.get("chains") or {}).get(chain)
        cand = []
        if m:
            cand.append(("mem", None if m.get("barcode") else m.get("name"), m.get("barcode")))
        if it.get("barcode"):
            cand.append(("bc", None, str(it["barcode"])))
        cand += [("bc", None, b) for b in (e.get("barcodes") or [])[:2]]
        for kind, q, b in cand:
            k = (it["id"], b or q)
            if (q or b) and k not in seen:
                seen.add(k)
                qs.append({"key": f"{it['id']}|{kind}|{len(qs)}", "q": q or "", "barcode": b})
    return qs


def words_of(name):
    """Meaningful words of a product name: no numbers, sizes or one-letter words, any script."""
    return [w for w in norm_text(name).replace(".", " ").replace('"', " ").replace("'", " ").split()
            if len(w) >= 2 and not re.fullmatch(r"[\d%]+", w)]


def same_word(a, b):
    """Same word allowing plural / gender / prefix endings (banana ~ bananas, a Hebrew singular ~ its plural)."""
    if a == b:
        return True
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= 3 and n >= min(len(a), len(b)) - 1


def relevance(it, p):
    """(coverage, extra): how much of the asked name the product's name shows (0..1), and how many more words the
    product has. A product that shows none of the asked words (a search engine's fuzzy filler) scores 0."""
    want = words_of(it.get("name"))
    if not want:
        return 1.0, 0
    have = words_of(p.get("name"))
    hit = sum(1 for w in want if any(same_word(w, h) for h in have))
    extra = sum(1 for h in have if not any(same_word(w, h) for w in want))
    return hit / len(want), extra


def rank_cands(items, cands):
    """Best match first, so the picker sees real candidates before filler: coverage of the asked words, then fewer
    extra words (bananas before banana yogurt), then the asked way of selling (by kg or by unit). Stable otherwise."""
    for it in items:
        lst = cands.get(it["id"])
        if not lst or len(lst) < 2:
            continue
        want_kg = it.get("unit") == "kg"

        def key(p):
            cov, extra = relevance(it, p)
            return (-round(cov, 2), extra, 0 if (p.get("sold_by") == "kg") == want_kg else 1)
        lst.sort(key=key)


def short_name(it):
    return len(words_of(it.get("name"))) <= 2 and not it.get("barcode")


def weak(it, cands):
    """No candidate shows most of the asked words: the search found filler, not the product."""
    return not any(relevance(it, p)[0] >= 0.6 for p in cands.get(it["id"]) or [])


def toggle_number(w):
    """The other number of a word: singular <-> plural. Hebrew (-ה/-ות, -ים) and Latin scripts (-s); else None.
    Some site searches match whole words only (a singular finds the chips and drinks, the plural the fruit)."""
    if re.fullmatch(r"[\u0590-\u05ff]{3,}", w):
        if w.endswith("ות") and len(w) > 4:
            return w[:-2] + "ה"
        if w.endswith("ים") and len(w) > 4:
            return w[:-2]
        if w.endswith("ה"):
            return w[:-1] + "ות"
        return w + "ים"
    if re.fullmatch(r"[a-z]{3,}", w):
        return w[:-1] if w.endswith("s") else w + "s"
    return None


def number_queries(it):
    """The asked name with its words in the other number (all words, then the first word alone)."""
    words = (it.get("name") or "").split()
    if not words or len(words) > 3:
        return []
    flipped = [toggle_number(w) or w for w in words]
    out = [" ".join(flipped)]
    if len(words) > 1 and flipped[0] != words[0]:
        out.append(flipped[0])
    return [q for q in out if q != text_query(it)]


def fallback_queries(it):
    """Other ways to ask a site's search for the same thing: the name alone, its first two words, each long word
    alone (longest first), and the longest word without its last letter (singular / plural endings)."""
    name = (it.get("name") or "").strip()
    out = []

    def add(q):
        if q and q != text_query(it) and q not in out:
            out.append(q)
    add(name)
    for q in number_queries(it):
        add(q)
    words = name.split()
    if len(words) > 2:
        add(" ".join(words[:2]))
    ws = sorted(set(words_of(name)), key=len, reverse=True)
    for w in ws[:3]:
        add(w)
    if ws and len(ws[0]) >= 4:
        add(ws[0][:-1])
    return out[:6]


def merge_results(res, cands):
    for key, prods in (res or {}).items():
        iid = key.split("|")[0]
        lst = cands.setdefault(iid, [])
        have = {p["id"] for p in lst}
        for p in prods or []:
            if p.get("id") and p["id"] not in have:
                lst.append(clean_barcode(p))
                have.add(p["id"])


def search_known(chain, items, mem, limit):
    """Phase 1: remembered products and barcodes."""
    cands = {}
    try:
        q1 = memory_queries(chain, items, mem)
        if q1:
            merge_results(storeapi.search(chain, q1, limit), cands)
    except Exception as e:  # noqa: BLE001 - one chain failing must not stop the others
        return chain, cands, str(e)[:400]
    return chain, cands, None


def search_open(chain, items, mem, limit, cands):
    """Phase 2 text search only for items still open; phase 3 shorter words for items with no result at all."""
    err = None
    try:
        open_items = [it for it in items if not auto_pick(it, chain, cands, mem)]
        q2 = [{"key": f"{it['id']}|text|{i}", "q": text_query(it), "barcode": None} for i, it in enumerate(open_items)]
        if q2:
            merge_results(storeapi.search(chain, q2, limit), cands)
        q3 = []
        for it in open_items:
            if weak(it, cands):
                qs = fallback_queries(it)
            elif short_name(it):      # one or two words match many things (banana: the fruit, chips, a drink)
                qs = number_queries(it)
            else:
                continue
            q3 += [{"key": f"{it['id']}|fb|{len(q3)}", "q": q, "barcode": None} for q in qs]
        if q3:
            merge_results(storeapi.search(chain, q3, limit), cands)
        rank_cands(items, cands)
    except Exception as e:  # noqa: BLE001
        err = str(e)[:400]
    if not err:
        err = search_health(items, cands)
    return chain, cands, err


REQUIRED = ("id", "name", "price", "url")


def search_health(items, cands):
    """A site that changed its pages often makes an adapter return nothing (or products without prices) instead of
    failing. Drop broken products; call the chain broken when it found real products for too few items."""
    bad = 0
    for iid, lst in cands.items():
        ok = [p for p in lst if all(p.get(k) not in (None, "") for k in REQUIRED)]
        bad += len(lst) - len(ok)
        cands[iid] = ok
    if len(items) < 4:
        return None
    found = sum(1 for it in items if cands.get(it["id"]))
    if found < 0.4 * len(items):
        why = f"products found for only {found} of {len(items)} items"
        if bad:
            why += f" ({bad} results had no id, name, price or link)"
        return why + ": the site may have changed; the adapter needs repair"
    return None


def auto_pick(it, chain, cands, mem):
    lst = [p for p in cands.get(it["id"], []) if p.get("in_stock", True) and diet_ok(it, p)]
    e = mem["items"].get(item_key(it)) or {}
    m = (e.get("chains") or {}).get(chain)
    # the asked barcode beats memory: an earlier run may have had to settle for another product
    if it.get("barcode"):
        for p in lst:
            if p.get("barcode") and str(p["barcode"]) == str(it["barcode"]):
                same_mem = m if m and m.get("id") == p["id"] else None
                ratio = (same_mem or {}).get("qty_ratio")
                return dict({"id": p["id"], "match": "exact", "why": "same barcode"},
                            **({"qty_ratio": ratio} if ratio else {}))
    if m:   # same id; or, for picks an agent made (other id scheme), the same barcode or the very same name
        for test in (lambda p: p["id"] == m["id"],
                     lambda p: m.get("barcode") and p.get("barcode") == str(m["barcode"]),
                     lambda p: m.get("name") and norm_text(p.get("name")) == norm_text(m["name"])):
            for p in lst:
                if test(p):
                    return {"id": p["id"], "match": m.get("match") or "equivalent", "why": "remembered",
                            "qty_ratio": m.get("qty_ratio")}
    for b in e.get("barcodes") or []:
        for p in lst:
            if p.get("barcode") == b:
                return {"id": p["id"], "match": "equivalent", "why": "same product as chosen at another store"}
    # the list names the store's product exactly (lists copied from a cart, a receipt or past orders): one product
    # with that very name (and size, when the list gives one) is that product
    name, size = norm_text(it.get("name")), norm_text(it.get("size"))
    names = {name, norm_text(f"{it.get('name')} {it.get('size')}")} if size else {name}
    same = [p for p in lst if name and norm_text(p.get("name")) in names]
    if size:            # a size on the list must agree with the product's size (or be part of its name)
        same = [p for p in same if norm_text(p.get("size")) in ("", size) or size in norm_text(p.get("name"))]
    if len(same) == 1:
        return {"id": same[0]["id"], "match": "exact" if it.get("brand") else "equivalent", "why": "same name"}
    return None


def fmt_price(p):
    if p.get("price") is None:
        return "?"
    return f"{p['price']}/kg" if p.get("sold_by") == "kg" else f"{p['price']}"


def option_line(i, p):
    bits = [f"{LETTERS[i]}) {p.get('name')}", fmt_price(p)]
    if p.get("size"):
        bits.append(str(p["size"]))
    if p.get("sold_by") == "kg":
        bits.append(f"by kg, step {p.get('step')}")
    if p.get("brand"):
        bits.append(str(p["brand"]))
    if p.get("promo_text"):
        bits.append("promo: " + str(p["promo_text"])[:60])
    if not p.get("in_stock", True):
        bits.append("OUT OF STOCK")
    return " · ".join(bits)


def item_line(it):
    q = f"{it.get('qty')} {'kg' if it.get('unit') == 'kg' else 'unit'}"
    extra = [x for x in (it.get("brand"), it.get("size")) if x]
    diet = ",".join(it.get("dietary") or [])
    tag = " PRICE CHECK ONLY" if it.get("check") else ""
    sub = "" if it.get("allow_substitution", True) else " · exact only"
    return (f"## {it['id']}: {it.get('name')}" + (f" ({', '.join(map(str, extra))})" if extra else "") +
            f" — {q} [{it.get('category') or '-'}]" + (f" · dietary: {diet}" if diet else "") + sub + tag)


def write_todo(run, items, chains, auto):
    cands = {c: load(os.path.join(run, "cands", f"{c}.json"), {}) for c in chains}
    lines, n = [], 0
    for it in items:
        block = []
        for c in chains:
            if (auto.get(it["id"]) or {}).get(c):
                continue
            opts = (cands[c].get(it["id"]) or [])[:SHOW]
            n += 1
            if not opts:
                block.append(f"- {c}: (nothing found)")
            else:
                block.append(f"- {c}:\n" + "\n".join("    " + option_line(i, p) for i, p in enumerate(opts)))
        if block:
            lines.append(item_line(it))
            lines.extend(block)
    head = ("# Choose a product per item and store\n"
            f"Write RUN/match/picks.json (RUN = {run}). For each item and store: the option letter, or an object "
            "(see fastshop.py --help). Same product first (brand, type, size, variety, fat %, flavour); else the "
            "store's similar product (match \"substitution\", note \"similar: <what differs>\", size within about "
            "±30%, cheapest per kg/l among fitting ones) of the SAME kind and flavour/variant (fusilli not macaroni, "
            "rolls not bread, strawberry not strawberry-peach, plain coffee not a barista blend): only brand, store "
            "brand or size may differ, else {\"missing\": \"not found\"}; a dietary item only with a product that states it; an "
            "\"exact only\" item never a substitution. Quantities are computed by the script; give \"qty\" only "
            "when the store sells it differently (e.g. units asked, store sells by kg). Nothing fits: "
            "{\"search\": \"broader words\"} once, else {\"missing\": \"not found\"}.\n\n")
    with open(os.path.join(run, "match", "todo.md"), "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")
    return n


def cmd_search(run, chains, limit):
    items = run_items(run)
    mem = memory()
    os.makedirs(os.path.join(run, "cands"), exist_ok=True)
    os.makedirs(os.path.join(run, "match"), exist_ok=True)
    errors = {}
    # only the chains searched now start over (their option letters refer to the old candidate lists); other chains'
    # automatic and manual picks stay, so a chain can join later in the same run (e.g. after learning its adapter)
    auto = {iid: {c: v for c, v in per.items() if c not in chains}
            for iid, per in (load(os.path.join(run, "match", "auto.json"), {}) or {}).items()}
    picks_file = os.path.join(run, "match", "picks.json")
    old = load(picks_file, None)
    if old:
        save(picks_file + ".old", old)
        save(picks_file, {iid: {c: v for c, v in per.items() if c not in chains} for iid, per in old.items()})
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(chains))) as ex:
        known = list(ex.map(lambda c: search_known(c, items, mem, limit), chains))
        # chains searched earlier in this run count too
        have = {c[:-5]: load(os.path.join(run, "cands", c), {}) or {}
                for c in os.listdir(os.path.join(run, "cands")) if c.endswith(".json")}
        have.update({c: v for c, v, _ in known})
        if enrich_items(items, have):
            save_items(run, items)
        failed = {c: err for c, _, err in known if err}
        full = list(ex.map(lambda k: k if k[2] else search_open(k[0], items, mem, limit, k[1]), known))
        errors.update(failed)
        for chain, cands, err in full:
            save(os.path.join(run, "cands", f"{chain}.json"), cands)
            if err:
                errors[chain] = err
            for it in items:
                a = auto_pick(it, chain, cands, mem)
                if a:
                    auto.setdefault(it["id"], {})[chain] = a
    ok_chains = [c for c in chains if c not in errors]
    save(os.path.join(run, "match", "auto.json"), auto)
    todo = write_todo(run, items, ok_chains, auto)
    n_auto = sum(1 for per in auto.values() for c in per if c in chains)
    return {"items": len(items), "auto": n_auto, "todo": todo, "todo_file": os.path.join(run, "match", "todo.md"),
            "errors": errors}


def cmd_research(run, chains):
    items = run_items(run)
    picks = load(os.path.join(run, "match", "picks.json"), {}) or {}
    todo = {}
    for iid, per in picks.items():
        for c, p in (per or {}).items():
            if isinstance(p, dict) and p.get("search") and c in chains:
                todo.setdefault(c, []).append({"key": f"{iid}|re|{len(todo.get(c, []))}", "q": p["search"], "barcode": None})
    found = {}
    for c, qs in todo.items():
        cands = load(os.path.join(run, "cands", f"{c}.json"), {}) or {}
        try:
            fresh = {}
            merge_results(storeapi.search(c, qs), fresh)
            for iid, lst in fresh.items():          # the new results go first: they answer Claude's question
                ids = {p["id"] for p in lst}
                cands[iid] = lst + [p for p in cands.get(iid, []) if p["id"] not in ids]
            rank_cands([it for it in items if it["id"] in fresh], cands)
        except Exception as e:  # noqa: BLE001
            found[c] = {"error": str(e)[:300]}
            continue
        save(os.path.join(run, "cands", f"{c}.json"), cands)
        found[c] = {iid: len(lst) for iid, lst in fresh.items()}
        for q in qs:            # the old answer is replaced: Claude picks again from the new todo
            picks[q["key"].split("|")[0]].pop(c, None)
    save(os.path.join(run, "match", "picks.json"), picks)
    auto = load(os.path.join(run, "match", "auto.json"), {}) or {}
    # rewrite todo with only the items that still need a choice
    done = {(iid, c) for iid, per in picks.items() for c in per}
    keep = {iid: dict(v) for iid, v in auto.items()}
    for iid, c in done:
        keep.setdefault(iid, {})[c] = {"id": None}
    n = write_todo(run, items, chains, keep)
    return {"new_candidates": found, "todo": n}


# ---------- quantities ----------

def q_round(x, step):
    """Nearest multiple of step, at least one step."""
    n = (x / step).quantize(Decimal(1), ROUND_HALF_UP)
    return max(Decimal(1), n) * step


def plan_line(it, p, pick):
    """Cart quantity for one item: (qty Decimal, unit, extra fields)."""
    extra = {}
    want = money(it.get("qty")) or Decimal(1)
    same_amount = packs_for_amount(it, p)
    if same_amount:
        n, bought = same_amount
        total = money(it.get("pack_total_kg")) * want
        extra["pack_equiv"] = f"{n.normalize():f} packings = {bought.normalize():f} kg (asked {total.normalize():f} kg)"
        if abs(bought - total) > total * Decimal("0.02"):
            extra["size_factor"] = str((total / bought).quantize(Decimal("0.001")))
        return n, "unit", extra
    if pick.get("qty"):
        q = money(pick["qty"])
        return q, ("kg" if p.get("sold_by") == "kg" else "unit"), extra
    if pick.get("qty_ratio") and p.get("sold_by") != "kg" and it.get("unit") != "kg":
        return (want * money(pick["qty_ratio"])).quantize(Decimal(1), ROUND_HALF_UP), "unit", extra
    if p.get("sold_by") == "kg":
        step = money(p.get("step")) or Decimal("0.5")
        if it.get("unit") == "kg":
            return q_round(want, step).normalize(), "kg", extra
        extra["note_qty"] = "units asked, sold by kg: one step per unit"   # Claude should have given qty
        return (step * want).normalize(), "kg", extra
    if it.get("unit") == "kg":
        pk = money(p.get("net_kg")) if p.get("net_kg") not in (None, "") else kg_of(p.get("size"))
        if pk:
            extra["pack_kg"] = str(pk.normalize())
            n = (want / pk).quantize(Decimal(1), ROUND_HALF_UP)
            return max(Decimal(1), n), "unit", extra
        extra["pack_kg"] = None
        extra["note_qty"] = "pack weight not shown: 1 pack"
        return Decimal(1), "unit", extra
    return want.quantize(Decimal(1), ROUND_CEILING) if want != want.to_integral() else want, "unit", extra


def size_factor(it, p):
    a = kg_of(it.get("size"))
    b = money(p.get("net_kg")) if p.get("net_kg") not in (None, "") else kg_of(p.get("size"))
    if a and b and abs(a - b) / a > Decimal("0.02"):
        return str((a / b).quantize(Decimal("0.001")))
    return None


# Multi-buy wording, in many languages. Add words here when a store's promotions are not read (tests in
# tests/test_fastshop.py). Currency: common symbols and codes, plus the profile's own symbol.
CUR = r"(?:\$U|U\$S|UYU|USD|EUR|[₪$€£¥₹₩₺₽₴₫฿₱¢]|R\$|US\$|A\$|C\$|zł|kr|Kč|Ft|lei|лв|CHF|Fr\.|RM|Rp|S/|AED|SAR|ש\"ח|円|元|руб)"
DEAL_UNIT = (r"(?:יח['׳\"]?|יחידות|ק\"ג|קג|kg|kilo|units?|pcs?|pk|packs?|st(?:k|ück)?|uds?|unid(?:ades)?|pz|pezzi|"
             r"szt|ks|kpl|stuks?|db|buc|шт|個|点|件|个|개)")
FOR_WORD = (r"(?:ב-?|ב|for|för|por|pour|für|per|à|voor|za|al|a|fyrir|по|за|で|に|ל-?|/)")
BUY_WORD = (r"(?:קנו|buy|any|compra|comprá|compre|leve|lleva|llevá|llevando|achetez|kaufe|kauf|kup|koop|köp|kjøp|køb|acquista|prendi|"
            r"osta|kupi|купи|vásárolj|cumpără)")
NUM = r"(\d+(?:[.,]\d+)?)"


def _deal_res(symbol=None):
    cur = CUR if not symbol else r"(?:%s|%s)" % (re.escape(symbol), CUR[3:-1])
    buy = re.compile(BUY_WORD + r"\s*(\d+(?:\.\d+)?)(?![\d.]*\s*%).{0,80}?" + FOR_WORD +
                     r"\s*-?\s*(" + cur + r")?\s*" + NUM + r"\s*(" + cur + r")?", re.I)
    # "2 x $ 250" (Uruguay, Argentina): x means "for" only when a currency sign follows (else "6x100 g" is a size)
    by_x = re.compile(r"(?<![\d.,])(\d{1,2})\s*[x×]\s*(" + cur + r")\s*" + NUM + r"()", re.I)
    deal = re.compile(r"(\d+(?:\.\d+)?)(?![\d.]*\s*%)\s*" + DEAL_UNIT + r"?\.?\s*(?:[^\d]{0,40}?)" + FOR_WORD +
                      r"\s*-?\s*(" + cur + r")?\s*" + NUM + r"\s*(" + cur + r")?", re.I)
    return buy, deal, by_x


BUY_RE, DEAL_RE, BY_X_RE = _deal_res()
# "3x2" / "2x1" (take 3, pay 2): Spain and Latin America; never a size like "6x100 g"
TAKE_PAY_RE = re.compile(r"(?<![\d.,])([2-9])\s*[x×]\s*([1-8])(?![\d.,]|\s*(?:g|gr|kg|ml|cl|l|oz)\b)", re.I)
# "3 for 2", "3 al prezzo di 2", "3 pour le prix de 2", "betaal 2"
TAKE_PAY_WORDS = re.compile(r"(?<![\d.,])([2-9])\s*(?:for|för|por|pour|für|voor|za|al|per)\s*(?:le prix de |el precio de "
                            r"|il prezzo di |prezzo di |den preis von |de prijs van )?([1-8])(?![\d.,])"
                            r"|(?<![\d.,])([2-9])\D{0,20}?\b(?:pay|pague|paga|pagá|pagás|payez|zahl(?:e|en)?|betaal|zapłać|betal|"
                            r"maksa)\s*([1-8])(?![\d.,])", re.I)


# "Buy 1 Get 1 Free" / "Buy 2 get 1 free" (US, UK): take buy+get, pay buy
BOGO_RE = re.compile(r"\bbuy\s*(\d)\s*,?\s*get\s*(\d)\s*(?:free|for free|gratis)\b|\bbogo\b(?!\s*\d+\s*%)", re.I)
# "Buy 1 get 1 50% off" (US), "2ª unidad al 50%" / "2ª unidad -70%" / "segunda unidad a mitad de precio" (Spain,
# Latin America), "2e à -50%" (France), "2. Stück -50%" (Germany): the 2nd unit at a discount
SECOND_RE = re.compile(r"(?:\bbuy\s*1\s*,?\s*get\s*1\s*(\d{1,3})\s*%\s*off"
                       r"|(?:2\s*[ªaº°]|2nd|segunda|second[ae]?|2e|2\.)\s*(?:unidad|unid\.?|ud\.?|unité|stück|unit|item|"
                       r"unidade|pieza)?\s*(?:al|a|à|at|zu|para|con)?\s*(?:el\s*)?(-)?\s*(\d{1,3})\s*%"
                       r"|(?:2\s*[ªaº°]|segunda)\s*(?:unidad|unid\.?|ud\.?)?\s*a\s*mitad\s*de\s*precio)", re.I)


def _symbol():
    try:
        return (userdata.load_profile() or {}).get("currency_symbol")
    except (OSError, ValueError):
        return None


def promo_deal(text, price, symbol=None):
    """'2 for 36' / "קנו 2 יח' ב-₪28" / '1+1' / '3x2' / '2 za 10 zł' / '2点で300円' -> {"qty", "total", "text"}
    (only deals for 2+ units). `symbol` = the profile's currency symbol (read from the profile when not given)."""
    if not text:
        return None
    t = str(text).replace("״", '"').replace("׳", "'")
    m = re.search(r"(\d+)\s*\+\s*(\d+)(?!\s*%)", t)
    if m and price is not None:
        buy, free = int(m.group(1)), int(m.group(2))
        return {"qty": str(buy + free), "total": str((money(price) * buy).quantize(C2)), "text": text}
    m = BOGO_RE.search(t)
    if m and price is not None:
        buy, get = (int(m.group(1)), int(m.group(2))) if m.group(1) else (1, 1)
        return {"qty": str(buy + get), "total": str((money(price) * buy).quantize(C2)), "text": text}
    m = SECOND_RE.search(t)
    if m and price is not None:
        if m.group(1):                                   # "get 1 50% off": the 2nd costs 50% less
            pay2 = 100 - int(m.group(1))
        elif m.group(3):                                 # "al 50%" = pays 50%; "-70%" = pays 30%
            pay2 = 100 - int(m.group(3)) if m.group(2) else int(m.group(3))
        else:                                            # "a mitad de precio"
            pay2 = 50
        if 0 <= pay2 < 100:
            p = money(price)
            return {"qty": "2", "total": str((p + p * pay2 / 100).quantize(C2, ROUND_HALF_UP)), "text": text}
    m = TAKE_PAY_RE.search(t) or TAKE_PAY_WORDS.search(t)
    if m and price is not None and not re.search(CUR, t[m.end():m.end() + 3]):
        g = [x for x in m.groups() if x]
        take, pay = int(g[0]), int(g[1])
        if pay < take:
            return {"qty": str(take), "total": str((money(price) * pay).quantize(C2)), "text": text}
    buy_re, deal_re, by_x = _deal_res(symbol if symbol is not None else _symbol())
    m = buy_re.search(t) or by_x.search(t) or deal_re.search(t)
    if m:
        # the currency sign goes with the number, so money() can read '$ 1.250' (1250 where dots group thousands)
        q, tot = money(m.group(1)), money((m.group(2) or m.group(4) or "") + m.group(3))
        if q and tot and q >= 2:
            return {"qty": str(q.normalize()), "total": str(tot.quantize(C2)), "text": text}
    return None


# ---------- fill ----------

def resolve(run, chains):
    """{chain: {item_id: (product, pick)}} and missing {chain: [missing]}."""
    items = run_items(run)
    auto = load(os.path.join(run, "match", "auto.json"), {}) or {}
    picks = load(os.path.join(run, "match", "picks.json"), {}) or {}
    plan, missing = {c: {} for c in chains}, {c: [] for c in chains}
    for c in chains:
        cands = load(os.path.join(run, "cands", f"{c}.json"), {}) or {}
        for it in items:
            opts = cands.get(it["id"]) or []
            pk = (picks.get(it["id"]) or {}).get(c)
            a = (auto.get(it["id"]) or {}).get(c)
            prod, pick = None, {}
            if pk is not None:
                pick = {"pick": pk} if isinstance(pk, str) else dict(pk)
                if pick.get("missing") or pick.get("search"):
                    if not it.get("check"):
                        missing[c].append({"item_id": it["id"], "reason": pick.get("missing") or "not found",
                                           "note": pick.get("note") or (f"searched: {pick['search']}" if pick.get("search") else None)})
                    continue
                letter = str(pick.get("pick") or "").strip().lower()[:1]
                if letter and letter in LETTERS and LETTERS.index(letter) < len(opts):
                    prod = opts[LETTERS.index(letter)]
                elif pick.get("id"):
                    prod = next((p for p in opts if p["id"] == str(pick["id"])), None)
            elif a and a.get("id"):
                prod = next((p for p in opts if p["id"] == a["id"]), None)
                pick = {"match": a.get("match"), "note": None, "why": a.get("why"), "qty_ratio": a.get("qty_ratio")}
            if not prod:
                if not it.get("check"):
                    missing[c].append({"item_id": it["id"], "reason": "not found",
                                       "note": "no product found" if not opts else "no choice made"})
                continue
            if not diet_ok(it, prod, pick):
                if not it.get("check"):
                    missing[c].append({"item_id": it["id"], "reason": "dietary not available",
                                       "note": f"{prod.get('name')}: does not state " +
                                               ", ".join(it.get("dietary") or []).replace("_", " ")})
                continue
            if not it.get("allow_substitution", True) and pick.get("match") == "substitution" and not it.get("check"):
                missing[c].append({"item_id": it["id"], "reason": "substitution not allowed", "note": prod.get("name")})
                continue
            plan[c][it["id"]] = (prod, pick)
    return items, plan, missing


def build_ops(items_by_id, plan_c, cart, mode):
    """Cart changes for one chain. Returns (ops, wanted {pid: qty}, removed, preexisting)."""
    wanted, unit_of, ref_of, step_of, asked_kg = {}, {}, {}, {}, {}
    for iid, (p, pick) in plan_c.items():
        it = items_by_id[iid]
        if it.get("check"):
            continue
        q, unit, _ = plan_line(it, p, pick)
        wanted[p["id"]] = wanted.get(p["id"], Decimal(0)) + q
        if it.get("unit") == "kg":
            asked_kg[p["id"]] = asked_kg.get(p["id"], Decimal(0)) + (money(it.get("qty")) or Decimal(0))
        unit_of[p["id"]], ref_of[p["id"]], step_of[p["id"]] = unit, p.get("ref"), p.get("step")
    by_id = {ln["id"]: ln for ln in cart.get("lines") or []}
    ops, removed, pre = [], [], []
    for pid, q in wanted.items():
        cur = by_id.get(pid)
        target = q
        if cur and cur.get("unit") == "kg" and pid in asked_kg and \
                abs((money(cur.get("qty")) or Decimal(0)) - asked_kg[pid]) < Decimal("0.5"):
            continue                    # already by weight and within half a kilo of the asked weight: leave it
        if cur and cur.get("unit") != unit_of[pid]:
            # the line is in the cart by units and we want kg (or the other way): setting its number would mean
            # something else, so take it out and add it again the right way
            ops.append({"op": "remove", "id": pid, "ref": cur.get("ref"), "qty": 0, "unit": cur.get("unit")})
            cur = None
        cq = money(cur.get("qty")) if cur else None
        if cur and mode == "keep":
            target = max(q, cq or Decimal(0))
        if cur and cq == target:
            continue
        ops.append({"op": "set" if cur else "add", "id": pid, "ref": ref_of[pid], "qty": float(target),
                    "unit": unit_of[pid], "step": step_of[pid]})
    for ln in cart.get("lines") or []:
        if ln["id"] in wanted:
            continue
        rec = {"product_name": ln.get("name"), "product_code": ln["id"], "barcode": ln.get("barcode"),
               "qty": ln.get("qty"), "unit": ln.get("unit"), "line_total": str(ln.get("line_total")),
               "product_url": ln.get("url")}
        if mode == "clean":
            ops.append({"op": "remove", "id": ln["id"], "ref": ln.get("ref"), "qty": 0, "unit": ln.get("unit")})
            removed.append(dict(rec, reason="not on the list"))
        else:
            pre.append(rec)
    return ops, wanted, removed, pre


def s_money(v):
    m = money(v)
    return None if m is None else str(m.quantize(C2))


def fee_rules(chain):
    return (storeapi.load_mapping().get(chain) or {}).get("fees") or {}


def build_result(chain, items_by_id, plan_c, missing_c, cart, removed, pre, errors, mode, delivery):
    by_id = {ln["id"]: ln for ln in cart.get("lines") or []}
    share = {}
    for iid, (p, pick) in plan_c.items():
        if not items_by_id[iid].get("check"):
            share.setdefault(p["id"], []).append(iid)
    lines, checks, missing = [], [], list(missing_c)
    err_by_id = {e.get("id"): e.get("error") for e in errors or []}
    for iid, (p, pick) in plan_c.items():
        it = items_by_id[iid]
        promo = promo_deal(p.get("promo_text"), p.get("price"))
        if it.get("check"):
            checks.append({"item_id": iid, "product_name": p.get("name"), "product_code": p["id"],
                           "unit_price": s_money(p.get("price")), "regular_price": s_money(p.get("price")),
                           "promo_text": p.get("promo_text"), "promo_deal": promo, "promo_until": p.get("promo_until"),
                           "product_url": p.get("url"), "image_url": p.get("image_url"), "note": None})
            continue
        ln = by_id.get(p["id"])
        if not ln or not (money(ln.get("qty")) or 0) > 0:
            missing.append({"item_id": iid, "reason": "out of stock" if "stock" in str(err_by_id.get(p["id"]) or "") else "not found",
                            "note": f"{p.get('name')}: could not be added ({err_by_id.get(p['id']) or 'not in the cart after adding'})"})
            continue
        total = money(ln.get("line_total"))
        if ln.get("out_of_stock") or (total == 0 and (money(p.get("price")) or 0) > 0):
            missing.append({"item_id": iid, "reason": "out of stock",
                            "note": f"{p.get('name')}: in the cart at 0.00 (out of stock)"})
            continue
        q, unit, extra = plan_line(it, p, pick)
        ids = share.get(p["id"]) or [iid]
        if len(ids) > 1 and total is not None:          # two list items chose the same product: split the line
            qs = [plan_line(items_by_id[i], p, plan_c[i][1])[0] for i in ids]
            total = (total * q / sum(qs)).quantize(C2)
            qty_txt = str(q.normalize())
        else:
            qty_txt = str(money(ln.get("qty")).normalize())
        match = pick.get("match") or "equivalent"
        unit_price = p.get("price") if p.get("price") is not None else ln.get("unit_price")
        lq = money(ln.get("qty"))
        if p.get("price_per_kg") and total and lq and ln.get("unit") != "kg":
            # a pack priced by weight: the cart's price per pack, and the pack weight it implies
            unit_price = (total / lq).quantize(C2)
            extra["pack_kg"] = str((unit_price / money(p["price_per_kg"])).quantize(Decimal("0.01")))
        out = {"item_id": iid, "product_name": ln.get("name") or p.get("name"), "product_code": p["id"],
               "barcode": p.get("barcode") or ln.get("barcode"), "qty": qty_txt, "unit": ln.get("unit") or unit,
               "unit_price": s_money(unit_price),
               "line_total": s_money(total), "match": match, "promo_text": p.get("promo_text"),
               "promo_deal": promo, "promo_until": p.get("promo_until"), "size": p.get("size"),
               "product_url": p.get("url") or ln.get("url"), "image_url": p.get("image_url") or ln.get("image_url"),
               "note": pick.get("note") or extra.get("note_qty")}
        if "pack_kg" in extra:
            out["pack_kg"] = extra["pack_kg"]
        if pick.get("diet_confirmed"):
            out["diet_confirmed"] = pick["diet_confirmed"]
        if "pack_equiv" in extra:
            out["pack_equiv"] = extra["pack_equiv"]
            out["note"] = out["note"] or extra["pack_equiv"]
            if "size_factor" in extra:
                out["size_factor"] = extra["size_factor"]
        elif match == "substitution":
            sf = size_factor(it, p)
            if sf:
                out["size_factor"] = sf
        if pick.get("why") == "remembered":
            out["note"] = out["note"] or "same product as last time"
        lines.append(out)
    items_total = money(cart.get("items_total"))
    fee = money(cart.get("delivery_fee"))
    rules = fee_rules(chain)
    note_fee = None
    opts = [money(x) for x in cart.get("delivery_fee_options") or [] if money(x) is not None]
    if fee is None and not rules.get("fee"):
        if len(set(opts)) == 1:
            fee = opts[0]
            note_fee = "delivery fee from the store's delivery-area price (the cart does not price it yet)"
        elif opts:
            note_fee = ("delivery fee unknown: the store's areas charge " + " or ".join(sorted({str(o) for o in opts})) +
                        "; save the right one with `basket-shop store fees`")
    if rules.get("fee") and (fee is None or fee == 0):
        free_from = money(rules.get("free_from"))
        fee = money(rules["fee"])
        if free_from is not None and items_total is not None and items_total >= free_from:
            fee = money(rules.get("fee_above") or 0)
        note_fee = "delivery fee from the store's fee table (the cart does not show it)"
    status = "ok" if not missing and not errors else "partial"
    msg = [f"{len(lines)} of {len([i for i in items_by_id.values() if not i.get('check')])} items in the cart (filled by the store adapter)"]
    if removed:
        msg.append(f"{len(removed)} lines not on the list removed")
    if errors:
        msg.append("errors: " + "; ".join(f"{e.get('id')}: {e.get('error')}" for e in errors)[:300])
    if note_fee:
        msg.append(note_fee)
    return {
        "chain": chain, "status": status, "message": ". ".join(msg), "filled_by": "adapter", "cart_mode": mode,
        "lines": lines, "missing": missing, "preexisting_lines": pre, "removed_lines": removed, "checks": checks,
        "cart_total_site": s_money(cart.get("cart_total_site")), "items_total": s_money(items_total),
        "delivery_fee": s_money(fee),
        "cart_discounts": [{"text": d.get("text"), "amount": s_money(d.get("amount")), "min_spend": None}
                           for d in cart.get("discounts") or []],
        "min_order": s_money(cart.get("min_order") or rules.get("min_order")),
        "free_delivery_from": s_money(cart.get("free_delivery_from") or rules.get("free_from")),
        "delivery_fee_base": s_money(rules.get("fee") or cart.get("delivery_fee")),
        "cart_url": cart.get("cart_url"),
        "delivery": dict(delivery or {}, slots_seen=False, slots_open=None, slots=[],
                         note="delivery windows not read in the fast run: pick one at checkout"),
    }


def alias_to_cart(plan_c, cart):
    """A chosen product not in the cart, while a cart line has the very same name and unit (the site lists the
    same product under two ids): use the cart's line instead of adding a twin."""
    lines = cart.get("lines") or []
    taken = {p["id"] for p, _ in plan_c.values()}
    for iid, (p, pick) in list(plan_c.items()):
        if any(ln["id"] == p["id"] for ln in lines):
            continue
        for ln in lines:
            if ln["id"] not in taken and norm_text(ln.get("name")) == norm_text(p.get("name")):
                q = dict(p, id=ln["id"], ref=ln.get("ref") or p.get("ref"))
                plan_c[iid] = (q, pick)
                taken.add(ln["id"])
                break


def delivery_from_slots(raw, want):
    """The result's `delivery` from an adapter's slot list: the windows on the asked day (the report keeps the ones in
    the asked hours), the 3 nearest days with a free window when that day has none, or the earliest free window when
    no day was asked."""
    want = dict(want or {})
    date = want.get("date")
    free = sorted((s for s in raw.get("slots") or [] if s.get("free") is not False),
                  key=lambda s: (str(s.get("date")), str(s.get("from") or "")))
    out = dict(want, slots_seen=True, slots_open=None, slots=[], note="delivery windows read, not reserved",
               cutoff=raw.get("cutoff"))
    if raw.get("open") is False or (date and raw.get("horizon") and str(date) > str(raw["horizon"])):
        out["slots_open"] = False
        return out
    out["slots_open"] = True
    if free:
        out["earliest"] = free[0]
    if date:
        out["slots"] = [s for s in raw.get("slots") or [] if str(s.get("date")) == str(date)]
        if not any(s.get("free") is not False for s in out["slots"]):
            seen, alts = set(), []
            for s in free:
                if str(s["date"]) != str(date) and s["date"] not in seen and len(alts) < 3:
                    seen.add(s["date"])
                    alts.append(s)
            out["alternatives"] = alts
    return out


def read_slots(chain, want):
    """(delivery dict or None, how) - never raises: a chain whose slots cannot be read is still filled."""
    try:
        raw = storeapi.slots(chain)
    except Exception as e:  # noqa: BLE001
        return None, "error: " + str(e)[:200]
    if not raw or raw.get("supported") is False:
        return None, "unsupported"
    return delivery_from_slots(raw, want), "read"


def fill_chain(run, chain, items_by_id, plan_c, missing_c, mode, delivery, dry=False):
    try:
        cart = storeapi.call(chain, "cart")
        alias_to_cart(plan_c, cart)
        ops, wanted, removed, pre = build_ops(items_by_id, plan_c, cart, mode)
        if dry:
            names = {ln["id"]: ln.get("name") for ln in cart.get("lines") or []}
            names.update({p["id"]: p.get("name") for p, _ in plan_c.values()})
            return chain, {"ops": [dict(o, name=names.get(o["id"])) for o in ops], "missing": missing_c}
        res = {"done": [], "errors": []}
        if ops:
            res = storeapi.call(chain, "apply", ops) or res
            cart = storeapi.call(chain, "cart")
        out = build_result(chain, items_by_id, plan_c, missing_c, cart, removed, pre, res.get("errors"), mode, delivery)
        out["ops"] = len(ops)
        dv, how = read_slots(chain, delivery)
        if dv:
            out["delivery"] = dv
        elif how.startswith("error"):
            out["delivery"]["note"] = "delivery windows could not be read (" + how + "): pick one at checkout"
        else:
            out["delivery"]["note"] = ("this store's adapter cannot read delivery windows yet (learn them: MODE "
                                       "learn_slots); pick one at checkout")
        save(os.path.join(run, "results", f"{chain}.json"), out)
        return chain, {"status": out["status"], "lines": len(out["lines"]), "missing": [m["item_id"] for m in out["missing"]],
                       "removed": len(removed), "ops": len(ops), "errors": res.get("errors") or [], "slots": how}
    except Exception as e:  # noqa: BLE001
        return chain, {"status": "error", "error": str(e)[:400]}


def cmd_fill(run, chains, mode, delivery, dry=False):
    items, plan, missing = resolve(run, chains)
    by_id = {it["id"]: it for it in items}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(chains))) as ex:
        out = dict(ex.map(lambda c: fill_chain(run, c, by_id, plan[c], missing[c], mode, delivery, dry), chains))
    if not dry:
        cmd_remember(run)
    return out


def cmd_split(run, dry=False):
    """Make the two carts of RUN/split.json hold their own part of the split.

    Order matters: first every cart gets what it lacks, then the carts are read back, and only an item confirmed in
    the cart that should hold it is removed from the other one - a failed add never loses an item. Only products of
    this run are touched; anything the user added since stays. A quantity already in a cart is left as it is.
    """
    split = load(os.path.join(run, "split.json"), None)
    if not split or len(split.get("orders") or []) != 2:
        return {"error": "no split to apply: RUN/split.json is missing (the report recommends one cart)"}
    chains = [o["chain"] for o in split["orders"]]
    assigned = {iid: o["chain"] for o in split["orders"] for iid in o["item_ids"]}
    items = {it["id"]: it for it in run_items(run)}
    lines, carts = {}, {}
    for c in chains:
        res = load(os.path.join(run, "results", f"{c}.json"), None)
        if not res:
            return {"error": f"no result file for {c}: nothing was changed"}
        lines[c] = [ln for ln in res.get("lines") or [] if ln.get("item_id") in assigned]
        if not storeapi.adapter_for(c):
            return {"error": f"{c} has no store adapter, so its cart cannot be changed by script: nothing was changed"}
    for c in chains:        # both carts must be readable before either is touched
        try:
            carts[c] = storeapi.call(c, "cart")
        except Exception as e:  # noqa: BLE001
            return {"error": f"the {c} cart could not be read, nothing was changed: {str(e)[:300]}"}
    try:
        plan, _ = resolve(run, chains)
    except Exception:  # noqa: BLE001 - only used for the site's own add references
        plan = {c: {} for c in chains}
    products = {c: {p["id"]: p for p, _ in plan.get(c, {}).values()} for c in chains}
    by_pid = lambda cart: {ln["id"]: ln for ln in cart.get("lines") or []}
    name = lambda iid: (items.get(iid) or {}).get("name") or iid

    keep = {c: [ln for ln in lines[c] if assigned[ln["item_id"]] == c] for c in chains}
    keep_ids = {c: {ln["product_code"] for ln in keep[c]} for c in chains}
    drop = {c: [ln for ln in lines[c] if assigned[ln["item_id"]] != c and ln["product_code"] not in keep_ids[c]]
            for c in chains}
    adds, cannot = {}, {}
    for c in chains:
        have = by_pid(carts[c])
        adds[c] = []
        for ln in keep[c]:
            pid = ln["product_code"]
            if pid in have:
                continue
            prod = products[c].get(pid)
            if prod is None:
                cannot[ln["item_id"]] = "no longer in the cart it should stay in"
                continue
            adds[c].append({"op": "add", "id": pid, "ref": prod.get("ref"), "qty": float(money(ln.get("qty")) or 1),
                            "unit": ln.get("unit"), "step": prod.get("step")})
    if dry:
        out = {}
        for c in chains:
            have = by_pid(carts[c])
            adding = {o["id"] for o in adds[c]}
            out[c] = {"add": [ln.get("product_name") for ln in keep[c] if ln["product_code"] in adding],
                      "remove": [ln.get("product_name") for ln in drop[c] if ln["product_code"] in have]}
        return {"dry_run": True, "saves": split.get("saves"), "total": split.get("total"), "chains": out,
                "cannot_move": [name(i) for i in cannot]}

    errors = {c: [] for c in chains}

    def change(c, ops):
        if ops:
            try:
                errors[c] += (storeapi.call(c, "apply", ops) or {}).get("errors") or []
                carts[c] = storeapi.call(c, "cart")
            except Exception as e:  # noqa: BLE001
                errors[c].append({"id": None, "error": str(e)[:300]})

    for c in chains:
        change(c, adds[c])
    # an item arrived when every product of it is in its cart, in at least the quantity the report compared
    arrived = set()
    for iid, c in assigned.items():
        have = by_pid(carts[c])
        want = [ln for ln in keep[c] if ln["item_id"] == iid]
        ok = bool(want)
        for ln in want:
            cur = have.get(ln["product_code"])
            if not cur or cur.get("out_of_stock"):
                ok = False
            elif cur.get("unit") == ln.get("unit") and \
                    (money(cur.get("qty")) or Decimal(0)) < (money(ln.get("qty")) or Decimal(0)) - Decimal("0.05"):
                ok = False
        if ok:
            arrived.add(iid)
        elif iid not in cannot:
            cannot[iid] = "could not be added at the other store"

    removed = {}
    for c in chains:
        have = by_pid(carts[c])
        held = {ln["product_code"] for ln in drop[c] if ln["item_id"] not in arrived}
        going = {ln["product_code"]: ln for ln in drop[c] if ln["product_code"] in have and ln["product_code"] not in held}
        change(c, [{"op": "remove", "id": pid, "ref": have[pid].get("ref"), "qty": 0, "unit": have[pid].get("unit")}
                   for pid in going])
        left = by_pid(carts[c])
        removed[c] = [{"product_name": have[pid].get("name"), "product_code": pid, "qty": have[pid].get("qty"),
                       "unit": have[pid].get("unit"), "line_total": str(have[pid].get("line_total")),
                       "product_url": have[pid].get("url"), "reason": "moved to the other store (split)"}
                      for pid in going if pid not in left]
        errors[c] += [{"id": pid, "error": "still in the cart after removing"} for pid in going if pid in left]

    # "put them back" reads RUN/removed.json: add to it, never replace what is there
    saved = load(os.path.join(run, "removed.json"), {}) or {}
    for c in chains:
        old = {x.get("product_code") for x in saved.get(c) or []}
        saved[c] = (saved.get(c) or []) + [x for x in removed[c] if x["product_code"] not in old]
    save(os.path.join(run, "removed.json"), saved)

    out = {"applied": True, "chains": {}, "not_moved": [{"item": name(i), "why": w} for i, w in cannot.items()]}
    for c in chains:
        added = {o["id"] for o in adds[c]} & set(by_pid(carts[c]))
        out["chains"][c] = {"added": [ln.get("product_name") for ln in keep[c] if ln["product_code"] in added],
                            "removed": [x["product_name"] for x in removed[c]], "lines": len(carts[c].get("lines") or []),
                            "items_total": carts[c].get("items_total"), "cart_total_site": carts[c].get("cart_total_site"),
                            "cart_url": carts[c].get("cart_url"), "errors": errors[c]}
    save(os.path.join(run, "split_applied.json"), out)
    return out


def cmd_slots(run, chains, delivery):
    """Read the delivery windows again for chains already filled (e.g. right after their adapter learned `slots`) and
    put them into RUN/results/<chain>.json."""
    out = {}
    for c in chains:
        path = os.path.join(run, "results", f"{c}.json")
        res = load(path, None)
        dv, how = read_slots(c, delivery)
        if res is not None and dv:
            res["delivery"] = dv
            save(path, res)
        out[c] = how if res is not None else "no result file yet: run fill first"
    return out


def cmd_fix(run):
    import subprocess
    p = subprocess.run([sys.executable, os.path.join(HERE, "cartcheck.py"), "review", run], capture_output=True, text=True)
    issues = json.loads(p.stdout or "{}")
    items = {it["id"]: it for it in run_items(run)}
    report = {}
    for chain, lst in issues.items():
        res_p = os.path.join(run, "results", f"{chain}.json")
        res = load(res_p, {}) or {}
        if res.get("filled_by") != "adapter":
            continue
        ops = []
        for iss in lst:
            act = iss.get("action") or {}
            ln = next((l for l in res.get("lines") or [] if l.get("item_id") == iss.get("item_id")), None)
            if not ln:
                continue
            if act.get("do") == "set_qty":
                ops.append({"op": "set", "id": ln["product_code"], "qty": float(money(act["qty"])), "unit": ln.get("unit")})
            elif act.get("do") == "remove":
                ops.append({"op": "remove", "id": ln["product_code"], "qty": 0, "unit": ln.get("unit")})
        if not ops:
            continue
        r = storeapi.call(chain, "apply", ops) or {}
        cart = {l["id"]: l for l in (storeapi.call(chain, "cart") or {}).get("lines") or []}
        for ln in res.get("lines") or []:
            c = cart.get(ln.get("product_code"))
            if c and any(o["id"] == ln["product_code"] for o in ops):
                ln["qty"], ln["line_total"] = str(money(c["qty"]).normalize()), s_money(c.get("line_total"))
                if ln.get("pack_kg") is None and items.get(ln["item_id"], {}).get("unit") == "kg":
                    pass
            elif not c and any(o["id"] == ln.get("product_code") and o["op"] == "remove" for o in ops):
                res["lines"].remove(ln)
                res.setdefault("missing", []).append({"item_id": ln["item_id"], "reason": "not found", "note": "removed by review"})
        res.setdefault("review", []).extend({"item_id": i.get("item_id"), "kind": i.get("kind"), "fixed": True,
                                             "what": i.get("text")} for i in lst if (i.get("action") or {}).get("do") in ("set_qty", "remove"))
        save(res_p, res)
        report[chain] = {"ops": len(ops), "errors": r.get("errors") or []}
    return report


def cmd_remember(run):
    items = {it["id"]: it for it in run_items(run)}
    mem = memory()
    when = datetime.date.today().isoformat()
    n = 0
    for f in sorted(os.listdir(os.path.join(run, "results"))) if os.path.isdir(os.path.join(run, "results")) else []:
        if not f.endswith(".json") or f.count(".") > 1:
            continue
        res = load(os.path.join(run, "results", f), {}) or {}
        chain = res.get("chain") or f[:-5]
        lines = [ln for ln in res.get("lines") or [] if ln.get("match") in ("exact", "equivalent", "substitution")]
        remember_lines(mem, items, chain, lines, when)
        n += len(lines)
    save(picks_path(), mem)
    return {"remembered": n, "items": len(mem["items"])}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["search", "research", "fill", "fix", "remember", "lock", "release", "slots", "split"])
    ap.add_argument("--force", action="store_true", help="take over carts that another run holds")
    ap.add_argument("run")
    ap.add_argument("--chains", default="")
    ap.add_argument("--cart", choices=["clean", "keep"], default="clean")
    ap.add_argument("--delivery", default="{}")
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--dry-run", action="store_true", help="fill, split: print the cart changes, change nothing")
    a = ap.parse_args(argv)
    run = os.path.abspath(a.run)
    chains = [c for c in a.chains.split(",") if c]
    if a.cmd in ("search", "research", "fill", "lock", "slots") and not chains:
        ap.error("--chains is required")
    if a.cmd == "release":
        print(json.dumps({"released": runlock.release(run)}))
        return 0
    held = chains
    if a.cmd == "split":
        held = [o["chain"] for o in (load(os.path.join(run, "split.json"), {}) or {}).get("orders") or []]
    if a.cmd == "fix":
        held = [f[:-5] for f in os.listdir(os.path.join(run, "results"))
                if f.endswith(".json") and f.count(".") == 1] if os.path.isdir(os.path.join(run, "results")) else []
    if a.cmd not in ("remember", "slots") and not (a.cmd in ("fill", "split") and a.dry_run):
        busy = runlock.acquire(run, held, force=a.force)
        if busy:
            print(json.dumps({"error": runlock.message(busy), "busy": busy}, ensure_ascii=False, indent=1))
            return 1
    if a.cmd == "lock":
        out = {"locked": held}
    elif a.cmd == "search":
        out = cmd_search(run, chains, a.limit)
    elif a.cmd == "research":
        out = cmd_research(run, chains)
    elif a.cmd == "fill":
        out = cmd_fill(run, chains, a.cart, json.loads(a.delivery or "{}"), a.dry_run)
    elif a.cmd == "slots":
        out = cmd_slots(run, chains, json.loads(a.delivery or "{}"))
    elif a.cmd == "fix":
        out = cmd_fix(run)
    elif a.cmd == "split":
        out = cmd_split(run, a.dry_run)
        if not a.dry_run:
            runlock.release(run)
    else:
        out = cmd_remember(run)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
