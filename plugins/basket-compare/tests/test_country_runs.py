"""A whole fast run, offline, for users in other countries: setup -> search -> picks -> fill -> review -> collect ->
report, against fake stores that answer the way real ones there do (Uruguay: "$ 1.250" with dots grouping
thousands; Spain: "12,90 €" and "2ª unidad al 50%"; United States: pounds, "2/$5", "BOGO", month/day dates).
Nothing here knows a real store: the plugin must work from the user's own profile alone."""
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

import cartcheck
import fastshop as fs
import storeapi as sa
import userdata

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "shop" / "scripts"


class FakeStore:
    """A store adapter's answers: search by words or barcode, a cart that apply() changes."""

    def __init__(self, products, fmt, fee):
        self.products, self.fmt, self.fee, self.cart = products, fmt, fee, {}

    def search(self, queries, limit=8):
        out = {}
        for q in queries:
            words = [w for w in str(q.get("q") or "").lower().split() if len(w) > 2]
            hits = [p for p in self.products
                    if (q.get("barcode") and p.get("barcode") == q["barcode"]) or
                    (words and all(w in p["name"].lower() for w in words[:2]))]
            out[q["key"]] = [dict(p) for p in hits[:limit]]
        return out

    def call(self, method, *args):
        if method == "cart":
            lines, total = [], Decimal(0)
            for pid, qty in self.cart.items():
                p = next(x for x in self.products if x["id"] == pid)
                lt = Decimal(str(p["price"])) * qty
                total += lt
                lines.append({"id": pid, "ref": None, "name": p["name"], "barcode": p.get("barcode"),
                              "qty": str(qty), "unit": p["sold_by"], "unit_price": self.fmt(Decimal(str(p["price"]))),
                              "line_total": self.fmt(lt), "promo_text": p.get("promo_text"), "url": p["url"]})
            return {"lines": lines, "items_total": self.fmt(total), "cart_total_site": None,
                    "delivery_fee": self.fmt(self.fee), "discounts": [], "cart_url": "https://store.example/cart"}
        if method == "apply":
            done = []
            for op in args[0]:
                if op["op"] == "remove" or Decimal(str(op["qty"])) == 0:
                    self.cart.pop(op["id"], None)
                else:
                    self.cart[op["id"]] = Decimal(str(op["qty"]))
                done.append(op["id"])
            return {"done": done, "errors": []}
        raise AssertionError(method)


def prod(pid, name, price, sold_by="unit", size=None, promo=None, barcode=None):
    return {"id": pid, "ref": None, "name": name, "brand": None, "barcode": barcode, "size": size, "net_kg": None,
            "sold_by": sold_by, "step": 0.5 if sold_by == "kg" else None, "price": price, "promo_text": promo,
            "promo_until": None, "in_stock": True, "url": f"https://store.example/p/{pid}", "image_url": None}


COUNTRIES = {
    "UY": {
        "init": ["--country", "UY", "--country-name", "Uruguay", "--city", "Montevideo", "--city-local", "Montevideo",
                 "--language", "es", "--currency", "UYU", "--symbol", "$"],
        "fmt": lambda d: "$ " + f"{d.quantize(Decimal('1')):,}".replace(",", "."),
        "items": [{"id": "i1", "name": "Leche entera", "size": "1 l", "qty": "2", "unit": "unit"},
                  {"id": "i2", "name": "Yerba mate", "size": "1 kg", "qty": "1", "unit": "unit"},
                  {"id": "i3", "name": "Tomate", "qty": "1", "unit": "kg"}],
        "stores": {
            "tienda1": ([prod("a1", "Leche entera 1 l", 45, size="1 l"),
                         prod("a2", "Yerba mate 1 kg", 1250, size="1 kg", promo="2 x $U 2.300"),
                         prod("a3", "Tomate", 99, sold_by="kg")], 150),
            "tienda2": ([prod("b1", "Leche entera 1 l", 48, size="1 l"),
                         prod("b2", "Yerba mate 1 kg", 1190, size="1 kg", promo="Llevá 3 pagá 2"),
                         prod("b3", "Tomate", 89, sold_by="kg")], 0)},
        # tienda1: 2x45 + 1250 + 99 + 150 fee = 1589; tienda2: 2x48 + 1190 + 89 = 1375
        "totals": {"tienda1": Decimal("1589"), "tienda2": Decimal("1375")},
    },
    "ES": {
        "init": ["--country", "ES", "--country-name", "Spain", "--city", "Madrid", "--postal", "28001",
                 "--city-local", "Madrid", "--language", "es", "--currency", "EUR", "--symbol", "€"],
        "fmt": lambda d: f"{d.quantize(Decimal('0.01')):,}".replace(",", "X").replace(".", ",").replace("X", ".") + " €",
        "items": [{"id": "i1", "name": "Aceite de oliva virgen extra", "size": "1 l", "qty": "1", "unit": "unit"},
                  {"id": "i2", "name": "Pan de molde", "qty": "1", "unit": "unit"},
                  {"id": "i3", "name": "Naranjas", "qty": "2", "unit": "kg"}],
        "stores": {
            "super1": ([prod("a1", "Aceite de oliva virgen extra 1 l", "8.95", size="1 l"),
                        prod("a2", "Pan de molde blanco", "1.35", promo="2ª unidad al 50%"),
                        prod("a3", "Naranjas", "1.49", sold_by="kg")], "7.50"),
            "super2": ([prod("b1", "Aceite de oliva virgen extra 1 l", "1234.50", size="1 l"),  # a broken price
                        prod("b2", "Pan de molde integral", "1.20"),
                        prod("b3", "Naranjas", "1.29", sold_by="kg")], "5.90")},
        "totals": {"super1": Decimal("8.95") + Decimal("1.35") + Decimal("2.98") + Decimal("7.50")},
    },
    "US": {
        "init": ["--country", "US", "--country-name", "United States", "--city", "Austin", "--postal", "78701",
                 "--city-local", "Austin", "--language", "en", "--currency", "USD", "--symbol", "$"],
        "fmt": lambda d: "$" + f"{d.quantize(Decimal('0.01')):,}",
        # US lists say pounds: the list item is kept in kg (2 lb = 0.907 kg)
        "items": [{"id": "i1", "name": "Whole milk", "size": "1 gal", "qty": "1", "unit": "unit"},
                  {"id": "i2", "name": "Ground beef", "size": "1 lb", "qty": "2", "unit": "unit"},
                  {"id": "i3", "name": "Bananas", "qty": "0.907", "unit": "kg"}],
        "stores": {
            "market1": ([prod("a1", "Whole milk 1 gal", "3.99", size="1 gal", promo="2/$7"),
                         prod("a2", "Ground beef 80/20 1 lb", "5.49", size="1 lb", promo="BOGO"),
                         prod("a3", "Bananas", "1.30", sold_by="kg")], "9.95"),
            "market2": ([prod("b1", "Whole milk 1 gal", "4.29", size="1 gal"),
                         prod("b2", "Ground beef 1 lb", "4.99", size="1 lb"),
                         prod("b3", "Bananas", "1.21", sold_by="kg")], "0")},
        "totals": {"market2": Decimal("4.29") + Decimal("9.98") + Decimal("1.10")},   # 0.907 kg x 1.21
    },
}


@pytest.mark.parametrize("country", sorted(COUNTRIES))
def test_a_whole_fast_run(country, tmp_path, monkeypatch):
    c = COUNTRIES[country]
    home = tmp_path / "home"
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(home))
    assert userdata.main(["init"] + c["init"]) == 0
    stores = {}
    for key, (products, fee) in c["stores"].items():
        assert userdata.main(["add-chain", key, "--name", key.title(), "--home", f"https://{key}.example"]) == 0
        stores[key] = FakeStore(products, c["fmt"], Decimal(str(fee)))
    assert userdata.check()["ok"]
    monkeypatch.setattr(sa, "search", lambda k, q, limit=8: stores[k].search(q, limit))
    monkeypatch.setattr(sa, "call", lambda k, m, *a, **kw: stores[k].call(m, *a))
    monkeypatch.setattr(sa, "load_mapping", lambda: {})

    run = tmp_path / "runs" / "20261201-1000"
    (run / "results").mkdir(parents=True)
    items = [dict(it, brand=None, barcode=None, dietary=[], category="other", allow_substitution=True)
             for it in c["items"]]
    (run / "items.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    chains = sorted(stores)

    s = fs.cmd_search(str(run), chains, 6)
    assert not s["errors"], s
    # Claude's part: the first option for every open choice
    auto = json.loads((run / "match" / "auto.json").read_text(encoding="utf-8"))
    picks = {it["id"]: {ch: "a" for ch in chains if ch not in (auto.get(it["id"]) or {})} for it in items}
    (run / "match" / "picks.json").write_text(json.dumps(picks), encoding="utf-8")
    out = fs.cmd_fill(str(run), chains, "clean", {"date": None, "window": "any", "mode": "check"})
    assert all(v["status"] == "ok" for v in out.values()), out

    results = [json.loads((run / "results" / f"{ch}.json").read_text(encoding="utf-8")) for ch in chains]
    issues = cartcheck.review(items, results)
    env = dict(os.environ, BASKET_COMPARE_HOME=str(home))
    subprocess.run([sys.executable, str(SCRIPTS / "cartcheck.py"), "collect", str(run)], env=env, check=True,
                   capture_output=True)
    rep = subprocess.run([sys.executable, str(SCRIPTS / "report.py"), str(run / "run.json"),
                          "--out", str(tmp_path / "report.html")], env=env, capture_output=True, text=True)
    summary = json.loads(rep.stdout)
    by = {r["chain"]: {ln["item_id"]: ln for ln in r["lines"]} for r in results}
    if country == "ES":
        # "8,95 €" read as 8.95, and the store that read a price a thousand times too high is flagged for a check
        assert by["super1"]["i1"]["line_total"] == "8.95"
        assert [i["kind"] for i in issues["super2"]] == ["outlier"] and issues["super2"][0]["item_id"] == "i1"
        assert by["super1"]["i2"]["promo_deal"] == {"qty": "2", "total": "2.03", "text": "2ª unidad al 50%"}
    assert rep.returncode == 0, rep.stderr
    got = {r["chain"]: Decimal(r["with_fee"]) for r in summary["ranking"]}
    for ch, total in c["totals"].items():
        assert got[ch] == total, (country, got)
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    if country == "UY":
        assert "$1,375" in html or "$1.375" in html         # pesos with thousands, read from "$ 1.250"
    if country == "US":
        assert "Dec" not in summary.get("date", "") and "12/1" in html   # month/day
    if country == "US":
        assert by["market1"]["i1"]["promo_deal"]["total"] == "7.00"                  # 2/$7
        assert by["market1"]["i2"]["promo_deal"] == {"qty": "2", "total": "5.49", "text": "BOGO"}
    if country == "UY":
        assert by["tienda1"]["i2"]["line_total"] == "1250.00"                         # "$ 1.250", not 1.25
        assert by["tienda1"]["i2"]["promo_deal"]["total"] == "2300.00"               # "2 x $U 2.300"
