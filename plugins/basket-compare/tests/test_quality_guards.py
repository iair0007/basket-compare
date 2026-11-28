"""Guards added after a real run compared wrong prices, replaced a gluten-free product and let two runs share carts."""
from decimal import Decimal

import pytest

import cartcheck
import fastshop as fs
import runlock
import storeapi as sa



def prod(**kw):
    base = {"id": "p1", "ref": None, "name": "Product", "barcode": None, "size": None, "net_kg": None,
            "sold_by": "unit", "step": None, "price": 10, "promo_text": None, "in_stock": True, "url": "u"}
    base.update(kw)
    return base


NO_MEMORY = {"items": {}}


# ---------- impossible unit prices ----------

@pytest.mark.parametrize("qty,price,total", [("2", "0.79", "15.80"), ("1.5", "3.21", "34.35"), ("1.5", "2.97", "14.85"),
                                              ("1", "2.49", "7.90")])
def test_piece_price_instead_of_kg_price_is_broken(qty, price, total):
    assert cartcheck.price_broken({"qty": qty, "unit_price": price, "line_total": total})


@pytest.mark.parametrize("ln", [
    {"qty": "2", "unit_price": "7.90", "line_total": "17.38"},                       # weighed pack, a bit heavier
    {"qty": "1", "unit_price": "12.90", "line_total": "16.64"},
    {"qty": "3", "unit_price": "10", "line_total": "10", "promo_text": "3 for 10"},  # a real promotion
    {"qty": "2", "unit_price": "11.80", "line_total": "19.70"},
])
def test_honest_differences_are_not_broken(ln):
    assert not cartcheck.price_broken(ln)


def test_review_blocks_a_broken_price():
    items = [{"id": "i1", "qty": "2.17", "unit": "kg"}]
    res = [{"chain": "k", "status": "ok", "lines": [{"item_id": "i1", "qty": "2", "unit": "kg",
                                                     "unit_price": "0.79", "line_total": "15.80"}]}]
    assert [i["severity"] for i in cartcheck.review(items, res)["k"] if i["kind"] == "price_broken"] == ["block"]


# ---------- dietary ----------

ROLLS = {"id": "i28", "name": "לחמניות 420 גרם", "barcode": "7290013121127", "qty": "1", "unit": "unit"}


def test_claim_learned_from_the_same_barcode_at_one_store_guards_every_store():
    it = dict(ROLLS)
    cands = {"shopb": {"i28": [prod(name="לחמניות מיני ללא גלוטן", barcode="7290013121127")]}}
    assert fs.enrich_items([it], cands) and it["dietary"] == ["gluten_free"]
    assert not fs.diet_ok(it, prod(name="לחמניות עם שומשום 450 גר שמינייה"))
    assert fs.diet_ok(it, prod(name="לחמניס קפוא ללא גלוטן"))
    assert fs.diet_ok(it, prod(name="לחמיני'ס 420גרם", barcode="7290013121127"))   # the very product
    assert fs.diet_ok(it, prod(name="Rolls"), {"diet_confirmed": "label on the product page"})


def test_receipt_short_form_counts_as_gluten_free():
    it = {"id": "i41", "name": 'אצבעות שניצל לל"ג 600 גרם', "qty": "1", "unit": "unit"}
    fs.enrich_items([it], {})
    assert it["dietary"] == ["gluten_free"]


def test_remembered_wheat_product_is_not_picked_for_a_gluten_free_item():
    it = dict(ROLLS, dietary=["gluten_free"])
    mem = {"items": {fs.item_key(it): {"chains": {"k": {"id": "wheat", "match": "substitution"}}}}}
    assert fs.auto_pick(it, "k", {"i28": [prod(id="wheat", name="לחמניות עם שומשום")]}, mem) is None


def test_asked_barcode_beats_a_remembered_other_product():
    it = {"id": "i19", "name": "butter", "barcode": "7290116932033", "qty": "1", "unit": "unit"}
    mem = {"items": {fs.item_key(it): {"chains": {"r": {"id": "other", "match": "substitution"}}}}}
    cands = {"i19": [prod(id="other"), prod(id="asked", barcode="7290116932033")]}
    assert fs.auto_pick(it, "r", cands, mem)["id"] == "asked"


# ---------- multipacks ----------

def test_multipack_buys_the_same_weight_in_single_cups():
    it = {"id": "i37", "name": "יוגורט תות 12 יחידות", "barcode": "7290119383627", "qty": "1", "unit": "unit"}
    fs.enrich_items([it], {"r": {"i37": [prod(barcode="7290119383627", net_kg=1.2)]}})
    assert it["pack_total_kg"] == "1.2"
    q, unit, extra = fs.plan_line(it, prod(net_kg=0.15), {"qty": "12"})       # the rule wins over a guessed count
    assert (q, unit) == (Decimal(8), "unit") and "size_factor" not in extra
    q, _, _ = fs.plan_line(it, prod(net_kg=1.2), {})                          # the pack itself: one
    assert q == 1


def test_lighter_pack_with_the_same_count_stays_one_pack():
    it = {"id": "i42", "name": "פיתות 8 יח'", "qty": "1", "unit": "unit", "pack_total_kg": "0.92"}
    assert fs.plan_line(it, prod(name="8 פיתות", net_kg=0.5), {})[0] == 1


def test_half_size_multipack_is_bought_twice():
    it = {"id": "i37", "name": "yogurt 12 units", "qty": "1", "unit": "unit", "pack_total_kg": "1.2"}
    assert fs.plan_line(it, prod(name="yogurt 6 pack", net_kg=0.6), {})[0] == 2


# ---------- one run per cart ----------

def test_second_run_cannot_take_a_held_cart(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    monkeypatch.setattr(runlock.userdata, "data_dir", lambda: str(tmp_path))
    assert runlock.acquire("/runs/a", ["shopa", "shopb"], now=1000) == {}
    busy = runlock.acquire("/runs/b", ["shopc", "shopb"], now=1060)
    assert list(busy) == ["shopb"]
    assert runlock.acquire("/runs/c", ["shopc"], now=1061) == {}           # b claimed nothing
    assert runlock.acquire("/runs/a", ["shopa"], now=1100) == {}              # the owner continues
    assert runlock.acquire("/runs/b", ["shopa"], force=True, now=1101) == {}
    assert runlock.acquire("/runs/d", ["shopb"], now=1000 + runlock.TTL + 1) == {}   # abandoned run
    assert runlock.release("/runs/b") == ["shopa"]



# ---------- edge cases from real store data ----------

def test_percent_in_a_product_name_is_not_the_deal_quantity():
    d = fs.promo_deal("קנו 4 יח' רסק עגבניות 240 גר 22% ב-₪14.90", 4.5)
    assert d["qty"] == "4" and d["total"] == "14.90"


def test_zero_line_is_out_of_stock_not_free():
    assert cartcheck.price_broken({"qty": "1", "unit_price": "19.90", "line_total": "0"})
    assert cartcheck.price_broken({"qty": "1", "unit_price": "19.90", "line_total": "0",
                                   "promo_text": "קנו ממוצרי מחלבות גד ב-₪17.90"})
    assert not cartcheck.price_broken({"qty": "1", "unit_price": "9", "line_total": "0", "promo_text": "1+1"})
    items = {"i43": {"id": "i43", "name": "gouda", "qty": "1", "unit": "unit"}}
    plan = {"i43": (prod(id="g", price=19.9), {})}
    cart = {"lines": [{"id": "g", "qty": "1", "unit": "unit", "line_total": 0}], "items_total": 0}
    r = fs.build_result("k", items, plan, [], cart, [], [], [], "clean", {})
    assert not r["lines"] and r["missing"][0]["reason"] == "out of stock" and r["status"] == "partial"


def test_pack_priced_by_weight_takes_the_cart_price(monkeypatch):
    monkeypatch.setattr(fs, "fee_rules", lambda c: {})
    items = {"i1": {"id": "i1", "name": "cucumber", "qty": "2.17", "unit": "kg"}}
    plan = {"i1": (prod(id="c", price=7.9, price_per_kg=7.9), {})}
    cart = {"lines": [{"id": "c", "qty": "2", "unit": "unit", "line_total": 17.38}]}
    ln = fs.build_result("s", items, plan, [], cart, [], [], [], "clean", {})["lines"][0]
    assert (ln["unit_price"], ln["pack_kg"]) == ("8.69", "1.10") and not cartcheck.price_broken(ln)


def test_unknown_fee_uses_a_single_area_price_only(monkeypatch):
    monkeypatch.setattr(fs, "fee_rules", lambda c: {})
    one = fs.build_result("c", {}, {}, [], {"lines": [], "delivery_fee_options": [35.9]}, [], [], [], "clean", {})
    two = fs.build_result("c", {}, {}, [], {"lines": [], "delivery_fee_options": [35.9, 15]}, [], [], [], "clean", {})
    assert one["delivery_fee"] == "35.90" and two["delivery_fee"] is None and "unknown" in two["message"]


def test_setting_one_fee_keeps_the_rest_of_the_table(monkeypatch, capsys):
    m = {"shopa": {"fees": {"fee": "35.90", "free_from": "750", "fee_above": "15", "min_order": "350"}}}
    monkeypatch.setattr(sa, "load_mapping", lambda: m)
    monkeypatch.setattr(sa, "save_mapping", lambda x: None)
    sa.main(["fees", "shopa", "--fee", "29.90"])
    assert m["shopa"]["fees"] == {"fee": "29.90", "free_from": "750", "fee_above": "15", "min_order": "350"}
    sa.main(["fees", "shopa", "--fee-above", ""])
    assert "fee_above" not in m["shopa"]["fees"] and m["shopa"]["fees"]["free_from"] == "750"


def test_products_only_plan_says_known_fee_is_not_in_the_total():
    import report
    from test_shop_cartcheck import _no_window_run
    html = report.render(report.build(_no_window_run(None, "30")))
    assert "not in the total" in html


def test_weighed_line_compares_at_the_promotion_price():
    # regular 29.90/kg, cart charges 22.90 for 1 kg (promotion per kg); asked 1.33 kg
    item = {"id": "i20", "qty": "1.33", "unit": "kg"}
    ln = {"item_id": "i20", "qty": "1", "unit": "kg", "unit_price": "29.90", "line_total": "22.90",
          "promo_text": 'כרעיים עוף טרי מהדרין ב-22.90 ש"ח לק"ג'}
    total, info = cartcheck.comparable(item, [ln])
    assert total == Decimal("30.46") and info["weight"] == Decimal("1")


# ---------- branch and delivery area (a cart on a branch that does not deliver to the user's city) ----------

def test_whoami_and_cart_get_the_users_city(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(sa.userdata, "load_profile", lambda: {"area": {"city": "Rehovot", "city_local": "רחובות"}})
    monkeypatch.setattr(sa, "chain_info", lambda k: {"home": "https://x"})
    monkeypatch.setattr(sa, "ensure_open", lambda *a: None)
    monkeypatch.setattr(sa, "adapter_for", lambda k: "platform1")
    monkeypatch.setattr(sa.userdata, "data_dir", lambda: str(tmp_path))
    (tmp_path / "adapters").mkdir()
    (tmp_path / "adapters" / "platform1.js").write_text("({name: 'platform1'})")
    monkeypatch.setattr(sa, "browser", lambda args, timeout: (seen.setdefault("code", open(args[-1]).read()), (0, "### Result\n\"{\\\"ok\\\": true, \\\"result\\\": null}\""))[1])
    sa.call("shopa", "whoami")
    assert '[{"cities": ["Rehovot", "רחובות"]}]' in seen["code"]          # no postal code / country in this profile


def test_preflight_moves_a_wrong_branch_by_itself(monkeypatch):
    calls = []
    answers = {"whoami": [{"state": "wrong_branch", "note": "x"}, {"state": "ok", "note": None}],
               "set_branch": [{"changed": True, "from": "North", "to": "Center", "area": "Rishon LeZion"}],
               "cart": [{"lines": [], "items_total": 1, "delivery_fee": 35.9}]}
    monkeypatch.setattr(sa, "adapter_for", lambda k: "platform1")
    monkeypatch.setattr(sa, "area_cities", lambda: ["Rehovot"])
    monkeypatch.setattr(sa, "call", lambda k, m, *a, **kw: (calls.append(m), answers[m].pop(0))[1])
    r = sa.preflight_one("shopa")
    assert calls == ["whoami", "set_branch", "whoami", "cart"]
    assert r["state"] == "ok" and r["branch_changed"]["to"] == "Center"
