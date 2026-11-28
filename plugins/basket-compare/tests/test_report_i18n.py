import json
from decimal import Decimal

import pytest

import report


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    yield tmp_path
    report.load_language("en")


RUN = {
    "date": "2026-11-23", "language": "es", "currency_symbol": "€",
    "items": [{"id": "i1", "name": "leche", "qty": "1", "unit": "unit"}],
    "chains": {"a": {"name": "Tienda A"}, "b": {"name": "Tienda B"}},
    "results": [
        {"chain": "a", "status": "ok", "delivery_fee": "0", "cart_total_site": "1234.50",
         "lines": [{"item_id": "i1", "product_name": "Leche", "qty": "1", "unit_price": "1234.50",
                    "line_total": "1234.50", "match": "exact"}]},
        {"chain": "b", "status": "ok", "delivery_fee": "0", "cart_total_site": "1300",
         "lines": [{"item_id": "i1", "product_name": "Leche B", "qty": "1", "unit_price": "1300",
                    "line_total": "1300", "match": "exact"}]},
    ],
}


def save(home, lang, labels):
    path = home / "labels.json"
    path.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    return report.save_strings(lang, str(path))


def test_strings_list_has_formats_and_labels(home):
    s = report.missing_strings("es")
    assert s["_money"] == "{symbol}{amount}" and "Where to buy your list" in s
    assert "Fruit & vegetables" in s and "Mon" in s and "out of stock" in s
    assert "asked {want}, the cart has {qty}" in s  # cartcheck review texts too


def test_validation_rejects_changed_tags_and_placeholders():
    ok = report.valid_translation
    assert ok("<b>{n} not in this cart</b>", "<b>{n} no están en este carrito</b>")
    assert not ok("<b>{n} not in this cart</b>", "<b>no están en este carrito</b>")  # lost {n}
    assert not ok("<b>{n} not in this cart</b>", "<b onclick='x()'>{n} no</b>")  # changed tag
    assert not ok("Summary", "<script>alert(1)</script>")
    assert not ok("Summary", "Resumen {x}")
    assert ok("_decimal", ",") and ok("_thousands", " ") and not ok("_decimal", "x")
    assert ok("_money", "{amount} {symbol}") and not ok("_money", "{amount}")


def test_spanish_report(home):
    res = save(home, "es", {"Where to buy your list": "Dónde comprar tu lista", "Summary": "Resumen",
                            "Mon": "lun", "_money": "{amount} {symbol}", "_decimal": ",", "_thousands": ".",
                            "Summary ": "x", "Stores": "<i>Tiendas</i>"})
    assert res["rejected"] == ["Summary ", "Stores"]
    assert json.loads((home / "i18n" / "es.json").read_text(encoding="utf-8"))["Summary"] == "Resumen"
    report.SYMBOL = "€"
    report.load_language("es")
    assert report.fmt(Decimal("1234.5")) == "1.234,50 €"
    assert report.day("2026-11-23") == "lun 23/11"
    page = report.render(report.build(RUN))
    assert "<html lang='es' dir='ltr'>" in page
    assert "Dónde comprar tu lista" in page and "Resumen" in page
    assert "Stores" in page  # rejected translation falls back to English
    assert "1.234,50 €" in page


def test_hebrew_is_rtl_and_english_default(home):
    save(home, "he", {"Summary": "סיכום"})
    report.load_language("he")
    page = report.render(report.build(dict(RUN, language="he")))
    assert "dir='rtl'" in page and "סיכום" in page
    report.load_language("en")
    report.SYMBOL = "€"
    page = report.render(report.build(RUN))
    assert "<html lang='en' dir='ltr'>" in page and "Where to buy your list" in page
    assert report.fmt(Decimal("1234.5")) == "€1,234.50"


def test_bad_language_code(home):
    assert "error" in save(home, "../x", {})
