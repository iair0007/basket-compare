import json
import os

import pytest

import userdata


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BASKET_COMPARE_HOME", str(tmp_path))
    return tmp_path


def test_no_profile(home):
    assert userdata.load_profile() is None
    assert userdata.check()["ok"] is False
    assert userdata.main(["show"]) == 1


def test_init_add_chain_check(home):
    assert userdata.main(["init", "--country", "es", "--country-name", "Spain", "--city", "Madrid",
                          "--language", "es", "--currency", "eur", "--symbol", "€"]) == 0
    prof = userdata.load_profile()
    assert prof["area"] == {"country": "ES", "country_name": "Spain", "city": "Madrid", "postal_code": None}
    assert prof["currency"] == "EUR" and userdata.currency_symbol() == "€"
    assert userdata.check()["problems"] == ["no chains registered: run add-chain"]

    assert userdata.main(["add-chain", "mercadona", "--name", "Mercadona", "--home", "https://tienda.mercadona.es/",
                          "--aliases", "merca", "--club"]) == 0
    chains = userdata.load_chains()
    assert [c["key"] for c in chains] == ["mercadona"]
    c = chains[0]
    assert c["aliases"] == ["mercadona", "merca"] and c["club"] is True and "mcp_server" not in c
    assert c["login"] is None and c["delivers"] == "unknown"
    assert userdata.load_profile()["clubs"] == ["mercadona"]
    chk = userdata.check()
    assert chk["ok"] is True and chk["problems"] == [] and "city_local" in chk["hints"][0]   # older profile: hint only
    assert userdata.main(["set", "area", '{"country": "ES", "country_name": "Spain", "city": "Madrid", '
                                         '"city_local": "Madrid", "postal_code": null}']) == 0
    assert userdata.check() == {"ok": True, "problems": [], "hints": []}
    assert userdata.chain_labels() == {"mercadona": {"name": "Mercadona", "name_en": "Mercadona"}}

    assert userdata.main(["add-chain", "mercadona", "--name", "X", "--home", "https://x.example/"]) == 2
    assert userdata.main(["remove-chain", "mercadona"]) == 0
    assert userdata.load_chains() == [] and userdata.load_profile()["clubs"] == []


def test_bad_keys_and_urls(home):
    assert userdata.main(["add-chain", "Bad-Key", "--name", "X", "--home", "https://x.example/"]) == 2
    assert userdata.main(["add-chain", "good", "--name", "X", "--home", "http://x.example/"]) == 2
    assert not os.path.exists(os.path.join(home, "chains"))


def test_set_area_drops_street(home):
    userdata.main(["set", "area", json.dumps({"country": "IL", "city": "Tel Aviv", "street": "Main 1"})])
    assert userdata.load_profile()["area"] == {"country": "IL", "city": "Tel Aviv"}


def test_check_flags_street_address(home):
    prof = {"area": {"country": "IL", "city": "X", "address": "Main 1"}, "language": "he", "currency": "ILS",
            "currency_symbol": "₪"}
    probs = userdata.check(prof, [{"key": "a1", "home": "https://a.example/"}])["problems"]
    assert any("street address" in p for p in probs)
