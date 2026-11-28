"""Things that must work for users outside the first test market: other languages' deals, currencies without cents,
the postal code, removing a chain everywhere and the doctor."""
import json
from decimal import Decimal

import pytest

import doctor
import fastshop as fs
import report
import storeapi as sa
import userdata


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    return tmp_path


def profile(home, **area):
    a = {"country": "PL", "country_name": "Poland", "city": "Warsaw", "city_local": "Warszawa"}
    a.update(area)
    (home / "profile.json").write_text(json.dumps({"version": 1, "area": a, "language": "pl", "currency": "PLN",
                                                   "currency_symbol": "zł"}), encoding="utf-8")


@pytest.mark.parametrize("text,price,qty,total", [
    ("2 za 10 zł", 6, "2", "10.00"),                 # Polish
    ("2 voor €5", 3, "2", "5.00"),                   # Dutch
    ("2 för 30 kr", 18, "2", "30.00"),               # Swedish
    ("2点で300円", 180, "2", "300.00"),               # Japanese
    ("2 por R$ 10,90", 6, "2", "10.90"),             # Brazil, decimal comma
    ("2 for £3.50", 2, "2", "3.50"),                 # UK
    ("3x2", "1.50", "3", "3.00"),                    # take 3 pay 2 (Spain, Latin America)
    ("2x1", 4, "2", "4.00"),
    ("3 for 2", "0.80", "3", "1.60"),
    ("Leve 3 pague 2", 5, "3", "10.00"),
    ("Nimm 3 zahl 2", 2, "3", "4.00"),
    # United States
    ("2/$5", 3, "2", "5.00"),
    ("Buy 1 Get 1 Free", 4, "2", "4.00"),
    ("BOGO", 4, "2", "4.00"),
    ("Buy 2 Get 1 Free", 3, "3", "6.00"),
    ("Buy 1 Get 1 50% off", 4, "2", "6.00"),
    ("2 for $5.00", 3, "2", "5.00"),
    # Spain
    ("2ª unidad al 50%", 2, "2", "3.00"),
    ("2ª unidad -70%", 2, "2", "2.60"),
    ("segunda unidad a mitad de precio", 2, "2", "3.00"),
    ("2 a 5,50 €", 3, "2", "5.50"),
    # Uruguay (voseo, "$U", dots grouping thousands)
    ("Llevá 3 pagá 2", 100, "3", "200.00"),
    ("2 x $U 250", 140, "2", "250.00"),
    ("2 unidades por $ 199", 120, "2", "199.00"),
    ("3 al prezzo di 2", 2, "3", "4.00"),
])
def test_multibuy_in_many_languages(text, price, qty, total):
    d = fs.promo_deal(text, price, symbol="¤")
    assert d and d["qty"] == qty and d["total"] == total


@pytest.mark.parametrize("text", ["6x100 g", "50% off", "save $1.00", "R$ 10,90", "-20%", "20% off"])
def test_not_a_multibuy(text):
    assert fs.promo_deal(text, 3, symbol="¤") is None


def test_profile_symbol_counts(monkeypatch):
    assert fs.promo_deal("2 for 12 lv", 7, symbol="lv")["total"] == "12.00"


def test_currency_without_cents():
    old = report.CENTS
    try:
        report.CENTS = Decimal(1)
        assert "1,235" in report.fmt(Decimal("1234.6")) and "." not in report.fmt(Decimal("1234.6"))
        report.CENTS = Decimal("0.01")
        assert "1,234.60" in report.fmt(Decimal("1234.6"))
    finally:
        report.CENTS = old
    assert "JPY" in report.NO_CENTS and "EUR" not in report.NO_CENTS


def test_adapters_get_postal_code_and_country(home):
    profile(home, postal_code="00-950")
    assert sa.area_opts() == {"cities": ["Warsaw", "Warszawa"], "postal": "00-950", "country": "PL"}
    profile(home)
    assert "postal" not in sa.area_opts()


def test_remove_chain_cleans_everything(home):
    profile(home)
    assert userdata.main(["add-chain", "biedra", "--name", "Biedronka", "--home", "https://x.pl", "--club"]) == 0
    (home / "adapters.json").write_text(json.dumps({"biedra": {"adapter": "a"}, "other": {"adapter": "b"}}))
    (home / "shop.json").write_text(json.dumps({"default_chains": ["biedra", "other"], "avoid": {"biedra": ["meat"]},
                                                "split_min_saving": 20}))
    (home / "picks.json").write_text(json.dumps({"items": {"mleko||": {"chains": {"biedra": {"id": "1"},
                                                                                  "other": {"id": "2"}}}}}))
    assert userdata.main(["remove-chain", "biedra"]) == 0
    assert json.loads((home / "adapters.json").read_text()) == {"other": {"adapter": "b"}}
    sj = json.loads((home / "shop.json").read_text())
    assert sj == {"default_chains": ["other"], "avoid": {}, "split_min_saving": 20}
    assert json.loads((home / "picks.json").read_text())["items"]["mleko||"]["chains"] == {"other": {"id": "2"}}
    assert "biedra" not in userdata.load_profile()["clubs"]


def test_doctor_without_profile_fails_with_a_fix(home):
    cs = {c["name"]: c for c in doctor.checks()}
    assert cs["profile"]["ok"] is False and "setup" in cs["profile"]["fix"]
    assert cs["data folder"]["ok"] is True


def test_doctor_with_profile(home):
    profile(home)
    userdata.main(["add-chain", "lidl", "--name", "Lidl", "--home", "https://lidl.pl"])
    cs = {c["name"]: c for c in doctor.checks()}
    assert cs["profile"]["ok"] and "Warsaw" in cs["profile"]["detail"]
    assert cs["chain lidl"]["ok"] is False and "shop-login @lidl" in cs["chain lidl"]["fix"]
