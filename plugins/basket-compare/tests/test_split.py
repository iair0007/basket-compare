"""The split: how the report explains it, and how `fastshop.py split` moves items between two carts."""
import json
from decimal import Decimal

import pytest

import fastshop
import report
import storeapi


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    yield tmp_path
    report.load_language("en")


def line(iid, pid, total, match="exact"):
    return {"item_id": iid, "product_name": pid, "product_code": pid, "qty": "1", "unit": "unit",
            "unit_price": total, "line_total": total, "match": match}


ITEMS = [{"id": i, "name": n, "qty": "1", "unit": "unit"} for i, n in (("i1", "rice"), ("i2", "oil"), ("i3", "tea"))]
RESULTS = [
    {"chain": "a", "status": "ok", "delivery_fee": "10", "cart_total_site": "130",
     "lines": [line("i1", "a1", "50"), line("i2", "a2", "20"), line("i3", "a3", "60")]},
    {"chain": "b", "status": "ok", "delivery_fee": "10", "cart_total_site": "145",
     "lines": [line("i1", "b1", "90"), line("i2", "b2", "25"), line("i3", "b3", "30", "substitution")]},
]
RUN = {"date": "2026-11-23", "currency_symbol": "€", "items": ITEMS, "split_min_saving": "5", "run_id": "20261123-1000",
       "chains": {"a": {"name": "Store A"}, "b": {"name": "Store B"}}, "results": RESULTS}


def test_split_sum_explains_the_saving(home):
    d = report.build(RUN)
    s = report.split_info(d, d["plan"])
    assert s["base"] == "a" and [x["id"] for x in s["rows"]] == ["i3"]
    assert (s["price_gain"], s["fee_extra"], s["saves"]) == (Decimal(30), Decimal(10), Decimal(20))
    assert s["saves"] == s["price_gain"] - s["fee_extra"] + s["coupon_gain"]
    assert s["similar_gain"] == Decimal(30)


def test_report_has_table_button_and_warning(home):
    page = report.render(report.build(RUN))
    assert "Split your order and save" in page and "Buy these at" in page
    assert "claude-cli://open?q=%2Fbasket-compare%3Ashop%20apply%20split%2020261123-1000" in page
    assert "the split costs" in page        # the whole saving comes from a similar product
    assert "claude-cli://" not in report.render(report.build(dict(RUN, run_id=None)))


class Carts:
    """Two carts in memory behind storeapi.call."""

    def __init__(self, carts, refuse=()):
        self.carts, self.refuse, self.log = carts, set(refuse), []

    def call(self, chain, method, *args, **kw):
        cart = self.carts[chain]
        if method == "cart":
            return {"lines": [dict(v, id=k) for k, v in cart.items()], "items_total": len(cart)}
        for op in args[0]:
            self.log.append((chain, op["op"], op["id"]))
            if op["id"] in self.refuse:
                continue
            if op["op"] == "remove":
                cart.pop(op["id"], None)
            else:
                cart[op["id"]] = {"qty": str(op["qty"]), "unit": op["unit"], "name": op["id"], "line_total": 1}
        return {"done": [], "errors": []}


def make_run(tmp_path):
    run = tmp_path / "runs" / "20261123-1000"
    (run / "results").mkdir(parents=True)
    (run / "items.json").write_text(json.dumps(ITEMS))
    for r in RESULTS:
        (run / "results" / f"{r['chain']}.json").write_text(json.dumps(r))
    (run / "split.json").write_text(json.dumps({"saves": "20", "total": "110", "orders": [
        {"chain": "a", "item_ids": ["i1", "i2"]}, {"chain": "b", "item_ids": ["i3"]}]}))
    return str(run)


def full_carts():
    have = lambda *ids: {i: {"qty": "1", "unit": "unit", "name": i, "line_total": 1} for i in ids}
    return {"a": have("a1", "a2", "a3", "added-later"), "b": have("b1", "b2", "b3")}


def use(monkeypatch, carts):
    monkeypatch.setattr(storeapi, "call", carts.call)
    monkeypatch.setattr(storeapi, "adapter_for", lambda c: c)


def test_split_leaves_each_cart_its_own_part(home, monkeypatch):
    run, carts = make_run(home), Carts(full_carts())
    use(monkeypatch, carts)
    assert fastshop.cmd_split(run, dry=True)["chains"]["a"]["remove"] == ["a3"] and not carts.log
    out = fastshop.cmd_split(run)
    assert set(carts.carts["a"]) == {"a1", "a2", "added-later"} and set(carts.carts["b"]) == {"b3"}
    assert out["not_moved"] == [] and out["chains"]["b"]["removed"] == ["b1", "b2"]
    saved = json.loads((home / "runs" / "20261123-1000" / "removed.json").read_text())
    assert [x["product_code"] for x in saved["a"]] == ["a3"]


def test_split_keeps_an_item_that_did_not_arrive(home, monkeypatch):
    carts = full_carts()
    del carts["b"]["b3"]                     # b must add it, and the site refuses
    carts = Carts(carts, refuse={"b3"})
    run = make_run(home)
    (home / "runs" / "20261123-1000" / "match").mkdir()
    monkeypatch.setattr(fastshop, "resolve", lambda r, c: ({"a": {}, "b": {"i3": ({"id": "b3"}, {})}}, {}))
    use(monkeypatch, carts)
    out = fastshop.cmd_split(run)
    assert "a3" in carts.carts["a"]          # not lost: still where it was
    assert [x["item"] for x in out["not_moved"]] == ["tea"]
    assert ("b", "add", "b3") in carts.log and ("a", "remove", "a3") not in carts.log


def test_split_without_adapter_changes_nothing(home, monkeypatch):
    run, carts = make_run(home), Carts(full_carts())
    monkeypatch.setattr(storeapi, "call", carts.call)
    monkeypatch.setattr(storeapi, "adapter_for", lambda c: None if c == "b" else c)
    assert "error" in fastshop.cmd_split(run) and not carts.log
