"""fastshop / storeapi: the parts that need no browser (quantities, promotions, cart changes, memory, CLI output)."""
import json
import os
from decimal import Decimal

import fastshop as fs
import storeapi as sa


def prod(**kw):
    base = {"id": "p1", "ref": None, "name": "Product", "barcode": None, "size": None, "net_kg": None,
            "sold_by": "unit", "step": None, "price": 10, "promo_text": None, "in_stock": True, "url": "u"}
    base.update(kw)
    return base


# ---------- quantities ----------

def test_kg_item_loose_rounds_to_nearest_step():
    q, unit, _ = fs.plan_line({"qty": "2.17", "unit": "kg"}, prod(sold_by="kg", step=0.5), {})
    assert (q, unit) == (Decimal("2"), "kg")
    q, _, _ = fs.plan_line({"qty": "0.2", "unit": "kg"}, prod(sold_by="kg", step=0.5), {})
    assert q == Decimal("0.5")          # at least one step


def test_kg_item_in_packs_takes_closest_pack_count():
    q, unit, extra = fs.plan_line({"qty": "3", "unit": "kg"}, prod(net_kg=3.8), {})
    assert (q, unit, extra["pack_kg"]) == (Decimal(1), "unit", "3.8")      # 3 kg asked, 3.8 kg bags: 1, never 2
    q, _, extra = fs.plan_line({"qty": "1", "unit": "kg"}, prod(size="460 g"), {})
    assert q == Decimal(2) and extra["pack_kg"] == "0.46"


def test_kg_item_pack_weight_unknown_is_one_pack_with_note():
    q, unit, extra = fs.plan_line({"qty": "2", "unit": "kg"}, prod(size="about 10 units"), {})
    assert q == 1 and extra["pack_kg"] is None and "pack weight" in extra["note_qty"]


def test_explicit_qty_and_remembered_ratio():
    q, _, _ = fs.plan_line({"qty": "1", "unit": "unit"}, prod(), {"qty": "3"})
    assert q == Decimal(3)
    q, _, _ = fs.plan_line({"qty": "1", "unit": "unit"}, prod(), {"qty_ratio": "12"})
    assert q == Decimal(12)              # 1 pack of 12 cups asked, the store sells single cups


def test_size_factor_for_other_size():
    assert fs.size_factor({"size": "450 g"}, prod(size="400 g")) == "1.125"
    assert fs.size_factor({"size": "450 g"}, prod(size="450 g")) is None


# ---------- promotions ----------

def test_promo_deal_parsing():
    assert fs.promo_deal("קנו 2 ק\"ג עוף טרי ב-₪55", 44.9) == {"qty": "2", "total": "55.00", "text": "קנו 2 ק\"ג עוף טרי ב-₪55"}
    assert fs.promo_deal("2 יח'  ב- 32 ₪", 18)["qty"] == "2"
    assert fs.promo_deal("9 ב-₪30", 4.9)["total"] == "30.00"
    assert fs.promo_deal("2 for 5", 3)["qty"] == "2"
    assert fs.promo_deal("1+1", "23.90") == {"qty": "2", "total": "23.90", "text": "1+1"}
    assert fs.promo_deal("מיץ ענבים ב-11.90 ש\"ח", 13.6) is None        # a sale price, not a multi-buy
    assert fs.promo_deal(None, 1) is None


# ---------- cart changes ----------

def _plan(*pairs):
    return {iid: (p, {}) for iid, p in pairs}


def test_build_ops_clean_mode_adds_sets_removes():
    items = {"i1": {"id": "i1", "qty": "2", "unit": "unit"}, "i2": {"id": "i2", "qty": "1", "unit": "unit"}}
    plan = _plan(("i1", prod(id="a")), ("i2", prod(id="b")))
    cart = {"lines": [{"id": "a", "qty": "1", "unit": "unit", "name": "A"},
                      {"id": "x", "qty": "1", "unit": "unit", "name": "Old", "line_total": 5, "url": "ux"}]}
    ops, wanted, removed, pre = fs.build_ops(items, plan, cart, "clean")
    by = {(o["op"], o["id"]): o for o in ops}
    assert by[("set", "a")]["qty"] == 2 and ("add", "b") in by and ("remove", "x") in by
    assert removed[0]["product_name"] == "Old" and removed[0]["reason"] == "not on the list" and not pre


def test_build_ops_keep_mode_never_lowers_or_removes():
    items = {"i1": {"id": "i1", "qty": "1", "unit": "unit"}}
    cart = {"lines": [{"id": "a", "qty": "3", "unit": "unit"}, {"id": "x", "qty": "1", "unit": "unit", "name": "Old"}]}
    ops, _, removed, pre = fs.build_ops(items, _plan(("i1", prod(id="a"))), cart, "keep")
    assert ops == [] and removed == [] and pre[0]["product_code"] == "x"


def test_build_ops_leaves_weight_within_half_kilo():
    items = {"i1": {"id": "i1", "qty": "2.17", "unit": "kg"}}
    cart = {"lines": [{"id": "a", "qty": "2.5", "unit": "kg"}]}
    ops, *_ = fs.build_ops(items, _plan(("i1", prod(id="a", sold_by="kg", step=0.5))), cart, "clean")
    assert ops == []


def test_build_ops_unit_conflict_removes_then_adds():
    items = {"i1": {"id": "i1", "qty": "3", "unit": "kg"}}
    cart = {"lines": [{"id": "a", "qty": "1", "unit": "unit"}]}
    ops, *_ = fs.build_ops(items, _plan(("i1", prod(id="a", sold_by="kg", step=0.5))), cart, "clean")
    assert [o["op"] for o in ops] == ["remove", "add"] and ops[1]["unit"] == "kg" and ops[1]["qty"] == 3


def test_build_ops_skips_price_check_items():
    items = {"h1": {"id": "h1", "qty": "1", "unit": "unit", "check": True}}
    ops, wanted, *_ = fs.build_ops(items, _plan(("h1", prod(id="a"))), {"lines": []}, "clean")
    assert ops == [] and wanted == {}


def test_alias_to_cart_uses_same_named_line():
    plan = _plan(("i1", prod(id="new", name="Rolls 8 pack")))
    fs.alias_to_cart(plan, {"lines": [{"id": "old", "ref": "r", "name": "rolls  8 pack", "qty": "1", "unit": "unit"}]})
    assert plan["i1"][0]["id"] == "old"


def test_build_result_shape_and_fee_table(monkeypatch):
    monkeypatch.setattr(fs, "fee_rules", lambda c: {"fee": "35.90", "free_from": "750", "fee_above": "15"})
    items = {"i1": {"id": "i1", "qty": "2", "unit": "unit"}, "h1": {"id": "h1", "qty": "1", "unit": "unit", "check": True}}
    plan = {"i1": (prod(id="a", name="Milk", promo_text="2 for 12"), {"match": "exact"}),
            "h1": (prod(id="z", name="Coffee", price=30), {})}
    cart = {"lines": [{"id": "a", "qty": "2", "unit": "unit", "line_total": 12, "name": "Milk"}],
            "items_total": 12, "delivery_fee": 0, "discounts": [], "cart_url": "c"}
    r = fs.build_result("x", items, plan, [], cart, [], [], [], "clean", {"date": None})
    ln = r["lines"][0]
    assert ln["item_id"] == "i1" and ln["line_total"] == "12.00" and ln["promo_deal"]["total"] == "12.00"
    assert r["delivery_fee"] == "35.90" and r["status"] == "ok" and r["checks"][0]["product_name"] == "Coffee"
    assert r["delivery"]["slots_seen"] is False


def test_build_result_reports_product_that_did_not_land():
    items = {"i1": {"id": "i1", "qty": "1", "unit": "unit"}}
    plan = {"i1": (prod(id="a"), {})}
    r = fs.build_result("x", items, plan, [], {"lines": []}, [], [], [{"id": "a", "error": "out of stock"}], "clean", {})
    assert r["missing"][0]["reason"] == "out of stock" and r["status"] == "partial"


# ---------- memory ----------

def test_remember_and_auto_pick(tmp_path):
    mem = {"items": {}}
    items = {"i1": {"id": "i1", "name": "Yogurt", "qty": "1", "unit": "unit"}}
    fs.remember_lines(mem, items, "s1", [{"item_id": "i1", "product_code": "y12", "product_name": "Yogurt cup",
                                          "barcode": "7290000000017", "match": "equivalent", "qty": "12", "unit": "unit"}], "2026-01-01")
    e = mem["items"][fs.item_key(items["i1"])]
    assert e["chains"]["s1"]["qty_ratio"] == "12" and e["barcodes"] == ["7290000000017"]
    cands = {"i1": [prod(id="other"), prod(id="y12", name="Yogurt cup")]}
    a = fs.auto_pick(items["i1"], "s1", cands, mem)
    assert a["id"] == "y12" and a["why"] == "remembered" and a["qty_ratio"] == "12"
    # another store: the barcode chosen elsewhere settles it
    b = fs.auto_pick(items["i1"], "s2", {"i1": [prod(id="q", barcode="7290000000017")]}, mem)
    assert b["id"] == "q" and b["match"] == "equivalent"
    # nothing certain: no auto pick
    assert fs.auto_pick({"id": "i9", "name": "Bread"}, "s1", {"i9": [prod(id="b")]}, mem) is None


def test_auto_pick_same_barcode_is_exact():
    it = {"id": "i1", "name": "Bamba", "barcode": "7290000066318"}
    a = fs.auto_pick(it, "s", {"i1": [prod(id="x"), prod(id="b", barcode="7290000066318")]}, {"items": {}})
    assert a == {"id": "b", "match": "exact", "why": "same barcode"}


def test_auto_pick_skips_out_of_stock():
    it = {"id": "i1", "name": "Bamba", "barcode": "7290000066318"}
    assert fs.auto_pick(it, "s", {"i1": [prod(id="b", barcode="7290000066318", in_stock=False)]}, {"items": {}}) is None


def test_resolve_picks_letters_missing_and_exact_only(tmp_path):
    run = tmp_path / "run"
    (run / "cands").mkdir(parents=True)
    (run / "match").mkdir()
    (run / "items.json").write_text(json.dumps([
        {"id": "i1", "name": "A", "qty": "1", "unit": "unit"},
        {"id": "i2", "name": "B", "qty": "1", "unit": "unit", "allow_substitution": False},
        {"id": "i3", "name": "C", "qty": "1", "unit": "unit"}]))
    (run / "cands" / "s.json").write_text(json.dumps({"i1": [prod(id="a1"), prod(id="a2")], "i2": [prod(id="b1")],
                                                      "i3": [prod(id="c1")]}))
    (run / "match" / "auto.json").write_text("{}")
    (run / "match" / "picks.json").write_text(json.dumps({"i1": {"s": "b"}, "i2": {"s": {"pick": "a", "match": "substitution"}},
                                                          "i3": {"s": {"missing": "not found", "note": "none"}}}))
    items, plan, missing = fs.resolve(str(run), ["s"])
    assert plan["s"]["i1"][0]["id"] == "a2"
    assert {m["item_id"]: m["reason"] for m in missing["s"]} == {"i2": "substitution not allowed", "i3": "not found"}


def test_search_health_flags_a_site_that_changed():
    items = [{"id": f"i{n}"} for n in range(10)]
    assert fs.search_health(items, {"i0": [prod()], "i1": [prod()]}).startswith("products found for only 2 of 10")
    cands = {f"i{n}": [prod(price=None)] for n in range(10)}
    assert "no id, name, price or link" in fs.search_health(items, cands)
    assert cands["i0"] == []                     # broken products are dropped
    good = {f"i{n}": [prod()] for n in range(8)}
    assert fs.search_health(items, good) is None
    assert fs.search_health(items[:2], {}) is None    # too few items to judge


# ---------- storeapi ----------

def test_parse_cli_output_ok_and_errors():
    out = '### Result\n"{\\"ok\\":true,\\"result\\":{\\"a\\":1}}"\n### Ran Playwright code\n```js\n...'
    assert sa.parse_cli_output(out) == {"a": 1}
    try:
        sa.parse_cli_output('### Result\n"{\\"ok\\":false,\\"error\\":\\"boom\\"}"\n')
        assert False
    except sa.AdapterError as e:
        assert "boom" in str(e)
    try:
        sa.parse_cli_output("### Error\npage.evaluate: TypeError: x is undefined\n")
        assert False
    except sa.AdapterError as e:
        assert "TypeError" in str(e)


def test_plugin_ships_no_store_adapter(tmp_path, monkeypatch):
    # every user's adapters are learned on their own computer: the plugin holds only the format description
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    shipped = os.listdir(os.path.join(os.path.dirname(__file__), "..", "adapters"))
    assert shipped == ["README.md"]
    assert sa.adapter_names() == [] and sa.adapter_path("anything") is None


def test_fees_command_and_mapping(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    assert sa.main(["fees", "shop1", "--fee", "35.90", "--free-from", "750"]) == 0
    m = json.loads((tmp_path / "adapters.json").read_text())
    assert m["shop1"]["fees"] == {"fee": "35.90", "free_from": "750"}


def test_adapters_come_from_the_users_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    os.makedirs(tmp_path / "adapters")
    (tmp_path / "adapters" / "shopa.js").write_text("({name: 'shopa'})")
    assert sa.adapter_path("shopa") == str(tmp_path / "adapters" / "shopa.js")
    assert sa.adapter_names() == ["shopa"]


def test_auto_pick_same_name_only_when_unique(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    mem = {"items": {}}
    it = {"id": "i1", "name": "חלב מהדרין 3%", "qty": "1", "unit": "unit"}
    one = {"i1": [prod(id="a", name="חלב מהדרין 3%"), prod(id="b", name="חלב מהדרין 3% בקבוק")]}
    assert fs.auto_pick(it, "x", one, mem)["id"] == "a"
    two = {"i1": [prod(id="a", name="חלב מהדרין 3%"), prod(id="b", name="חלב  מהדרין 3%")]}
    assert fs.auto_pick(it, "x", two, mem) is None           # two products with that name: Claude decides
    sized = dict(it, size="1 l")
    assert fs.auto_pick(sized, "x", {"i1": [prod(id="a", name="חלב מהדרין 3%", size="2 l")]}, mem) is None
    assert fs.auto_pick(sized, "x", {"i1": [prod(id="a", name="חלב מהדרין 3%", size="1 l")]}, mem)["id"] == "a"


def test_search_keeps_other_chains_picks(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    run = tmp_path / "run"
    (run / "match").mkdir(parents=True)
    fs.save(str(run / "items.json"), [{"id": "i1", "name": "x", "qty": "1", "unit": "unit"}])
    fs.save(str(run / "match" / "picks.json"), {"i1": {"old": "a", "new": "b"}})
    fs.save(str(run / "match" / "auto.json"), {"i1": {"old2": {"id": "1"}, "new": {"id": "2"}}})
    monkeypatch.setattr(fs, "search_known", lambda c, items, mem, limit: (c, {}, None))
    monkeypatch.setattr(fs, "search_open", lambda c, items, mem, limit, cands: (c, cands, None))
    out = fs.cmd_search(str(run), ["new"], 6)
    assert fs.load(str(run / "match" / "picks.json")) == {"i1": {"old": "a"}}
    assert fs.load(str(run / "match" / "auto.json")) == {"i1": {"old2": {"id": "1"}}}
    assert out["auto"] == 0 and out["todo"] == 1


# ---------- search quality ----------

def test_only_real_barcodes_are_used():
    assert fs.valid_barcode("7290107936309") and fs.valid_barcode("12345678")
    # a produce code or a site id is not a barcode: sent as one it returned unrelated products
    assert not fs.valid_barcode("134") and not fs.valid_barcode("") and not fs.valid_barcode("11111111")


def test_memory_drops_fake_barcodes(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    (tmp_path / "picks.json").write_text(json.dumps({"items": {"banana||": {
        "name": "banana", "barcodes": ["134", "7296073552086"],
        "chains": {"a": {"id": "1", "barcode": "134"}}}}}))
    e = fs.memory()["items"]["banana||"]
    assert e["barcodes"] == ["7296073552086"] and e["chains"]["a"]["barcode"] is None


def test_candidates_are_ranked_by_the_asked_words():
    it = {"id": "i1", "name": "בננה", "unit": "kg"}
    cands = {"i1": [prod(id="a", name="דנונה יווני 130 גר"), prod(id="b", name="משקה חלב בננה 1 ליטר"),
                    prod(id="c", name="בננה מובחרת", sold_by="kg")]}
    fs.rank_cands([it], cands)
    assert [p["id"] for p in cands["i1"]] == ["c", "b", "a"]
    assert fs.weak(it, {"i1": [prod(id="a", name="דנונה יווני 130 גר")]})


def test_word_numbers_and_variant_queries():
    assert fs.same_word("בננה", "בננות") and fs.same_word("banana", "bananas") and not fs.same_word("בננה", "דנונה")
    assert fs.number_queries({"name": "בננה"}) == ["בננות"]            # some searches match whole words only
    assert "bananas" in fs.fallback_queries({"name": "banana"})
    assert fs.fallback_queries({"name": "תפוח עץ פינק"})[0] == "תפוחים עץ פינקים" or "תפוח" in fs.fallback_queries({"name": "תפוח עץ פינק"})


# ---------- delivery windows ----------

SLOTS = {"slots": [{"date": "2026-12-03", "from": "08:00", "to": "10:00", "free": False},
                   {"date": "2026-12-04", "from": "08:00", "to": "10:00", "free": True, "fee": 10},
                   {"date": "2026-12-04", "from": "10:00", "to": "12:00", "free": True}], "horizon": "2026-12-16"}


def test_slots_on_the_asked_day_and_alternatives():
    d = fs.delivery_from_slots(SLOTS, {"date": "2026-12-04", "window": "any"})
    assert d["slots_seen"] and d["slots_open"] and len(d["slots"]) == 2 and "alternatives" not in d
    full = fs.delivery_from_slots(SLOTS, {"date": "2026-12-03", "window": "any"})      # the day is full
    assert [a["date"] for a in full["alternatives"]] == ["2026-12-04"]
    assert fs.delivery_from_slots(SLOTS, {"date": None})["earliest"]["date"] == "2026-12-04"
    assert fs.delivery_from_slots(SLOTS, {"date": "2026-12-30"})["slots_open"] is False   # beyond what the site opens


def test_report_reads_adapter_slots():
    import report
    d = fs.delivery_from_slots(SLOTS, {"date": "2026-12-04", "window": "morning"})
    assert report.delivery_of({"delivery": d}, {"date": "2026-12-04", "window": "morning"})["can"] is True
    d = fs.delivery_from_slots(SLOTS, {"date": "2026-12-03", "window": "any"})
    assert report.delivery_of({"delivery": d}, {"date": "2026-12-03", "window": "any"})["can"] is False


def test_adapter_without_slots_method_is_reported_unsupported(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    (tmp_path / "adapters").mkdir()
    (tmp_path / "adapters" / "a.js").write_text("({name:'a', async search(page){}, async cart(page){}})")
    (tmp_path / "adapters" / "b.js").write_text("({name:'b', async slots(page, opts){ return {slots: []}; }})")
    assert not sa.adapter_has("a", "slots") and sa.adapter_has("b", "slots")
