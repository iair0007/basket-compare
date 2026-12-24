import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "shop" / "scripts"))
import cartcheck  # noqa: E402
import report  # noqa: E402


def item(i, name, qty, unit="unit", **kw):
    return dict(id=i, name=name, qty=qty, unit=unit, category="other", allow_substitution=True, **kw)


def line(i, name, qty, unit, total, up=None, **kw):
    return dict(item_id=i, product_name=name, qty=qty, unit=unit, line_total=total, unit_price=up, match="equivalent",
                product_url=f"https://shop.example/{i}", **kw)


def res(chain, lines, fee="0.00", missing=(), total=None):
    return dict(chain=chain, status="ok", lines=lines, missing=list(missing), delivery_fee=fee,
                delivery_fee_base=fee, cart_total_site=total, cart_url=f"https://{chain}.example/cart")


def test_kg_of():
    assert cartcheck.kg_of('כ-3.8 קילו') == Decimal("3.8")
    assert cartcheck.kg_of('כ-460 גרם') == Decimal("0.460")
    assert cartcheck.kg_of('8×150 גרם') == Decimal("1.200")
    assert cartcheck.kg_of('כ-1.1 ק"ג (8.90 לק"ג)') == Decimal("1.1")
    assert cartcheck.kg_of(None) is None


def test_pack_count_closest_to_asked_weight():
    potatoes = item("i1", "תפוח אדמה", "3", "kg")
    r = res("shopa", [line("i1", "תפוח אדמה ארוז", "2", "unit", "44.84", "22.42", pack_kg="3.8")])
    iss = cartcheck.review([potatoes], [r])["shopa"]
    fix = [x for x in iss if x["kind"] == "qty_vs_weight"]
    assert fix and fix[0]["severity"] == "fix" and fix[0]["action"] == {"do": "set_qty", "qty": "1"}
    # compared per kg for the asked weight: 44.84 / 7.6 kg x 3 kg
    total, info = cartcheck.comparable(potatoes, r["lines"])
    assert total == Decimal("17.70") and info["weight"] == Decimal("7.6")


def test_outlier_and_unknown_pack_weight():
    it = item("i1", "תפוח אדמה", "3", "kg")
    rs = [res("a", [line("i1", "x", "3", "kg", "17.70", "5.90")]),
          res("b", [line("i1", "x", "3", "kg", "18.00", "6.00")]),
          res("c", [line("i1", "x", "2", "unit", "44.84", "22.42")])]
    kinds = {x["kind"] for x in cartcheck.review([it], rs)["c"]}
    assert {"outlier", "pack_weight_unknown"} <= kinds


def test_dietary_name_check():
    it = item("i1", "שניצל ללא גלוטן", "1", dietary=["gluten_free"])
    ok = res("a", [line("i1", "שניצל ללא גלוטן גדול", "1", "unit", "49.90", "49.90")])
    bad = res("b", [line("i1", "שניצל תירס", "1", "unit", "25.50", "25.50")])
    iss = cartcheck.review([it], [ok, bad])
    assert not [x for x in iss["a"] if x["kind"] == "dietary"]
    assert [x for x in iss["b"] if x["kind"] == "dietary"]


def test_merge_second_try():
    first = res("a", [line("i1", "x", "1", "unit", "5")], missing=[{"item_id": "i2", "reason": "not found"}])
    first["removed_lines"] = [{"product_name": "old"}]
    second = res("a", [line("i2", "y", "1", "unit", "7")], total="12.00")
    m = cartcheck.merge(first, second)
    assert {ln["item_id"] for ln in m["lines"]} == {"i1", "i2"}
    assert m["missing"] == [] and m["cart_total_site"] == "12.00" and m["removed_lines"]


def run_with(results, items, **kw):
    return dict(date="2026-11-22", items=items, results=results, chains={}, **kw)


def test_fair_comparison_leaves_out_rare_item():
    items = [item("i1", "a", "1"), item("i2", "b", "1"), item("i3", "gf", "1")]
    cheap = res("cheap", [line("i1", "a", "1", "unit", "10", "10"), line("i2", "b", "1", "unit", "10", "10")],
                missing=[{"item_id": "i3", "reason": "dietary not available"}], total="20")
    dear = res("dear", [line("i1", "a", "1", "unit", "15", "15"), line("i2", "b", "1", "unit", "15", "15"),
                        line("i3", "gf", "1", "unit", "50", "50")], fee="30", total="80")
    d = report.build(run_with([cheap, dear], items))
    assert d["common"] == ["i1", "i2"]
    assert [x["item"]["id"] for x in d["left_out"]] == ["i3"]
    assert d["plan"]["pick"]["orders"][0]["chain"] == "cheap"
    html = report.render(d)
    # the whole list is compared: cheap lacks i3, its price is estimated from the other store, and shown as such
    assert "estimated" in html and "https://shop.example/i3" in html
    assert d["ranking"][0]["chain"] == "cheap" and d["ranking"][0]["est_n"] == 1
    assert d["ranking"][0]["full_total"] > d["ranking"][0]["common_total"]
    assert d["plan_exact"]["pick"]["orders"][0]["chain"] == "cheap"      # the exact side note on the shared items


def test_estimate_scales_by_store_price_level():
    # "cheap" is half the price of "dear" on shared items; "cheap" lacks i4, which "dear" sells for 40: ~20, not 40
    cost = {"cheap": {f"i{k}": {"total": Decimal(10)} for k in (1, 2, 3)},
            "dear": {f"i{k}": {"total": Decimal(20)} for k in (1, 2, 3, 4)}}
    cost["dear"]["i4"] = {"total": Decimal(40)}
    est = report.estimate_missing(["cheap", "dear"], cost, ["i1", "i2", "i3", "i4", "i5"])
    assert est["cheap"] == {"i4": Decimal("20.00")} and est["dear"] == {}     # i5: no store has it, no estimate


def test_split_never_buys_an_estimated_item_at_the_store_that_lacks_it():
    items = [item("i1", "a", "1"), item("i2", "b", "1"), item("i3", "c", "1"), item("i4", "d", "1")]
    a = res("a", [line("i1", "a", "1", "unit", "10", "10"), line("i2", "b", "1", "unit", "10", "10"),
                  line("i3", "c", "1", "unit", "10", "10")], total="30")
    b = res("b", [line("i1", "a", "1", "unit", "30", "30"), line("i2", "b", "1", "unit", "30", "30"),
                  line("i4", "d", "1", "unit", "30", "30")], total="90")
    d = report.build(run_with([a, b], items))
    for o in d["plan"]["options"]:
        for x in o["orders"]:
            if len(o["orders"]) == 2:
                assert not x["est_ids"]


def test_free_delivery_cart_keeps_free_single_order():
    items = [item("i1", "a", "1")]
    r1 = res("free", [line("i1", "a", "1", "unit", "100", "100")], total="100")
    r1["delivery_fee_base"] = "35.90"
    r2 = res("paid", [line("i1", "a", "1", "unit", "90", "90")], fee="35.90", total="125.90")
    d = report.build(run_with([r1, r2], items))
    assert d["plan"]["pick"]["orders"][0]["chain"] == "free"
    assert d["plan"]["pick"]["total"] == Decimal("100")


def test_offer_that_pays_less_is_kept_and_marked():
    items = [item("i1", "a", "1")]
    # 1 costs 12 now, 2 for 12 -> taking 2 costs the same: pays less per unit, no extra cost
    ln = line("i1", "a", "1", "unit", "12.00", "12.00", promo_deal={"qty": "2", "total": "12.00", "text": "2 ב-12"})
    d = report.build(run_with([res("a", [ln]), res("b", [line("i1", "a", "1", "unit", "11", "11")])], items))
    assert d["offers"] and d["offers"][0]["cheaper"] is True
    assert "pays less" in report.render(d)


def test_deals_for_you_cards_with_pictures():
    items = [item("i1", "a", "1")]
    usual = [dict(id="h1", name="מוצרלה", times=6, last="2026-10-29", chains=["a"], score=2.5),
             dict(id="h2", name="פטריות", times=5, last="2026-10-29", chains=["a"], score=2.2)]
    ra = res("a", [line("i1", "a", "1", "unit", "10", "10")])
    ra["checks"] = [dict(item_id="h1", product_name="מוצרלה טרייה", unit_price="12.90", regular_price="15.90",
                         promo_text="ב-12.90", product_url="https://a.example/h1", image_url="https://img.example/h1.jpg")]
    rb = res("b", [line("i1", "a", "1", "unit", "11", "11")])
    rb["checks"] = [dict(item_id="h1", product_name="מוצרלה", unit_price="14.50", product_url="https://b.example/h1")]
    d = report.build(run_with([ra, rb], items, usual=usual))
    assert d["deals"][0]["id"] == "h1" and d["deals"][0]["off"] == Decimal("3.00")
    assert d["deals"][1]["checked"] is False  # h2 not priced: still shown
    html = report.render(d)
    assert "Deals for you" in html and "https://img.example/h1.jpg" in html and "https://a.example/h1" in html


def test_deals_only_run_without_list():
    usual = [dict(id="h1", name="x", times=4)]
    r = dict(chain="a", status="ok", lines=[], missing=[], checks=[dict(item_id="h1", unit_price="5", promo_text="1+1")])
    html = report.render(report.build(run_with([r], [], usual=usual)))
    assert "Deals for you" in html


def test_merge_deals_checks():
    first = res("a", [line("i1", "x", "1", "unit", "5")], total="5.00")
    m = cartcheck.merge(first, dict(chain="a", status="ok", lines=[], missing=[], checks=[dict(item_id="h1", unit_price="3")]))
    assert m["lines"] == first["lines"] and m["checks"][0]["item_id"] == "h1" and m["cart_total_site"] == "5.00"


def test_kg_of_other_languages():
    assert cartcheck.kg_of("approx. 1,5 kg") == Decimal("1.5")
    assert cartcheck.kg_of("Tomates cherry 460 gramos") == Decimal("0.460")
    assert cartcheck.kg_of("6 x 125 g") == Decimal("0.750")
    assert cartcheck.kg_of("2 lb bag") == Decimal("0.907")
    assert cartcheck.kg_of("12 oz") == Decimal("0.340")
    assert cartcheck.kg_of("Pack of 6") is None
    assert cartcheck.kg_of("500 grs") == Decimal("0.500")


def _no_window_run(fee_a, fee_b, **kw):
    """Two carts filled without a delivery time chosen on the site (fee unknown = None) and no delivery day asked."""
    items = [item("i1", "a", "1"), item("i2", "b", "1")]
    a = res("a", [line("i1", "a", "1", "unit", "10", "10"), line("i2", "b", "1", "unit", "10", "10")], fee=fee_a, total="20")
    b = res("b", [line("i1", "a", "1", "unit", "12", "12"), line("i2", "b", "1", "unit", "12", "12")], fee=fee_b, total="24")
    for r in (a, b):
        r["delivery"] = {"slots_seen": False, "slots_open": None, "slots": []}
    return run_with([a, b], items, **kw)


def test_no_delivery_time_chosen_still_recommends_the_cheaper_basket():
    for kw in ({}, {"delivery": {"date": None, "window": "any", "mode": "check"}}):
        d = report.build(_no_window_run(None, "30", **kw))
        # ranking and plan agree: products only, the unknown-fee store is not dropped
        assert d["winner"] == "a" and not d["fees_known"]
        assert [o["chain"] for o in d["plan"]["pick"]["orders"]] == ["a"]
        assert d["plan"]["pick"]["total"] == Decimal("20") and d["plan"]["blocked"] == {}
        assert all(len(o["orders"]) == 1 for o in d["plan"]["options"])  # no split on guessed fees
        html = report.render(d)
        assert "delivery fee unknown until a delivery time is chosen" in html and "No buying plan fits" not in html
        assert report.plan_summary(d["plan"])["pick"]["orders"][0]["fee"] is None


def test_no_fee_known_anywhere_still_gives_a_plan():
    d = report.build(_no_window_run(None, None))
    assert [o["chain"] for o in d["plan"]["pick"]["orders"]] == ["a"]
    assert "No buying plan fits" not in report.render(d)
