#!/usr/bin/env python3
"""The user's basket-compare profile and chain registry (stdlib only).

Everything personal lives in the data folder, never in the plugin:
  DATA = $BASKET_COMPARE_HOME or ~/.basket-compare
  DATA/profile.json        area, language, currency, clubs (no street address)
  DATA/chains/<key>.md     one file per supermarket chain the user shops at (frontmatter + site notes)
  DATA/browser/<key>/      that chain's browser profile (logins)
  DATA/history.json, DATA/runs/, DATA/reports/

profile.json:
  {"version": 1,
   "area": {"country": "ES", "country_name": "Spain", "city": "Madrid", "postal_code": "28001" or null,
            "city_local": "Madrid"},    # the city as the local shop sites write it (another script: "Αθήνα")
   "language": "es",                     # replies, reports and site searches
   "currency": "EUR", "currency_symbol": "€",
   "clubs": ["carrefour"],               # chain keys where the user has the loyalty card / club
   "no_delivery_days": ["sunday"],       # optional, learned in setup
   "researched": "2026-11-23"}

chains/<key>.md frontmatter (one `key: value` per line; lists as [a, b]):
  key, name (local name), name_en, aliases, home, login, delivers (yes | no | unknown),
  club (true | false), added (YYYY-MM-DD)

Commands:
  userdata.py path                    print DATA
  userdata.py show                    profile + chains as JSON (exit 1 when there is no profile yet)
  userdata.py chains                  JSON list of chains (frontmatter only)
  userdata.py check                   JSON {"ok", "problems": [...]} - is the profile complete and usable?
  userdata.py set KEY VALUE           set a top-level profile key (VALUE is JSON, or a plain string)
  userdata.py init --country CC --country-name N --city C [--postal P] --language L --currency CUR --symbol S
  userdata.py add-chain KEY --name N --home URL [--name-en N] [--aliases a,b] [--login URL] [--club] [--delivers yes]
  userdata.py remove-chain KEY        delete DATA/chains/KEY.md and the chain in adapters/shop/picks.json (login kept)
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import sys

KEY_RE = re.compile(r"^[a-z][a-z0-9]{1,30}$")
REQUIRED_AREA = ("country", "city")
REQUIRED = ("language", "currency", "currency_symbol")


def data_dir():
    return os.path.expanduser(os.environ.get("BASKET_COMPARE_HOME") or "~/.basket-compare")


def profile_path():
    return os.path.join(data_dir(), "profile.json")


def chains_dir():
    return os.path.join(data_dir(), "chains")


def load_profile():
    p = profile_path()
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_profile(prof):
    os.makedirs(data_dir(), exist_ok=True)
    tmp = profile_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(prof, f, ensure_ascii=False, indent=1)
    os.replace(tmp, profile_path())


def parse_frontmatter(txt):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", txt, re.S)
    if not m:
        return {}
    out = {}
    for ln in m.group(1).splitlines():
        if ":" not in ln or ln.lstrip().startswith("#"):
            continue
        k, v = ln.split(":", 1)
        k, v = k.strip(), v.strip()
        if v.startswith("[") and v.endswith("]"):
            v = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        elif v.lower() in ("true", "false"):
            v = v.lower() == "true"
        elif v.lower() in ("null", "~", ""):
            v = None
        out[k] = v
    return out


def load_chains():
    out = []
    for f in sorted(glob.glob(os.path.join(chains_dir(), "*.md"))):
        with open(f, encoding="utf-8") as fh:
            fm = parse_frontmatter(fh.read())
        if fm.get("key"):
            fm["file"] = f
            out.append(fm)
    return out


def chain_labels():
    """{key: {"name", "name_en"}} for report labels."""
    return {c["key"]: {"name": c.get("name") or c.get("name_en") or c["key"], "name_en": c.get("name_en") or ""}
            for c in load_chains()}


def currency_symbol(default="¤"):
    prof = load_profile() or {}
    return prof.get("currency_symbol") or prof.get("currency") or default


# Countries whose prices write the decimal with a comma and group thousands with a dot ("1.234,56").
# Only used to read an ambiguous '1.250' next to a currency sign; a profile "decimal": "," or "." overrides it.
COMMA_DECIMAL = set("""AR AT BA BE BO BR CL CO CR CZ DE DK EC ES FI FR GR HR HU ID IT LT LU LV NL NO PL PT PY RO RS
RU SE SI SK TR UA UY VE VN ZA""".split())


def decimal_comma(prof=None):
    prof = load_profile() if prof is None else prof
    prof = prof or {}
    if prof.get("decimal") in (",", "."):
        return prof["decimal"] == ","
    return ((prof.get("area") or {}).get("country") or "").upper() in COMMA_DECIMAL


def check(prof=None, chains=None):
    prof = load_profile() if prof is None else prof
    chains = load_chains() if chains is None else chains
    problems = []
    if not prof:
        return {"ok": False, "problems": ["no profile: run the setup skill"]}
    area = prof.get("area") or {}
    problems += [f"area.{k} missing" for k in REQUIRED_AREA if not area.get(k)]
    problems += [f"{k} missing" for k in REQUIRED if not prof.get(k)]
    if any(k in area for k in ("street", "address", "house", "apartment")):
        problems.append("area holds a street address: remove it (only country, city, postal code are kept)")
    if not chains:
        problems.append("no chains registered: run add-chain")
    for c in chains:
        if not KEY_RE.match(str(c.get("key"))):
            problems.append(f"chain key {c.get('key')!r} is not lowercase latin letters/digits")
        if not str(c.get("home") or "").startswith("https://"):
            problems.append(f"chain {c.get('key')}: home must be an https URL")
    hints = []
    if area.get("city") and not area.get("city_local"):
        hints.append("area.city_local missing: set it to the city as the local shop sites write it (store adapters "
                     "use it to keep each cart on the branch that delivers to the user)")
    return {"ok": not problems, "problems": problems, "hints": hints}


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def forget_chain(key):
    """Remove every trace of a chain from the data folder except its browser profile (the login):
    adapters.json, shop.json (default_chains, avoid), picks.json (remembered choices), profile clubs.
    Returns what was removed, for the user."""
    done = []
    d = data_dir()
    p = os.path.join(d, "adapters.json")
    m = _load_json(p, None)
    if isinstance(m, dict) and key in m:
        del m[key]
        _save_json(p, m)
        done.append("adapters.json")
    p = os.path.join(d, "shop.json")
    sj = _load_json(p, None)
    if isinstance(sj, dict):
        changed = False
        if key in (sj.get("default_chains") or []):
            sj["default_chains"] = [c for c in sj["default_chains"] if c != key]
            changed = True
        if isinstance(sj.get("avoid"), dict) and key in sj["avoid"]:
            del sj["avoid"][key]
            changed = True
        if changed:
            _save_json(p, sj)
            done.append("shop.json")
    p = os.path.join(d, "picks.json")
    pk = _load_json(p, None)
    if isinstance(pk, dict) and isinstance(pk.get("items"), dict):
        n = 0
        for it in pk["items"].values():
            if isinstance(it, dict) and key in (it.get("chains") or {}):
                del it["chains"][key]
                n += 1
        if n:
            _save_json(p, pk)
            done.append(f"picks.json ({n} remembered products)")
    prof = load_profile()
    if prof and key in (prof.get("clubs") or []):
        prof["clubs"].remove(key)
        save_profile(prof)
        done.append("profile clubs")
    return done


def chain_file_text(key, name, home, name_en=None, aliases=None, login=None, club=False, delivers="unknown"):
    aliases = aliases or [key]
    today = dt.date.today().isoformat()
    return (
        "---\n"
        f"key: {key}\nname: {name}\nname_en: {name_en or name}\n"
        f"aliases: [{', '.join(aliases)}]\nhome: {home}\nlogin: {login or 'null'}\n"
        f"delivers: {delivers}\nclub: {'true' if club else 'false'}\nadded: {today}\n"
        "---\n\n"
        f"# {name} online ({key})\n\n"
        f"- Home: {home}\n"
        "- Search: unknown yet (fill-cart writes what works).\n"
        "- Logged-in marker: unknown yet.\n"
        "- Cart page: unknown yet.\n"
        "- Delivery fee / minimum order / free delivery from: unknown yet.\n\n"
        "## Learned notes\n"
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("path")
    sub.add_parser("show")
    sub.add_parser("chains")
    sub.add_parser("check")
    s = sub.add_parser("set")
    s.add_argument("key")
    s.add_argument("value")
    i = sub.add_parser("init")
    for a in ("--country", "--country-name", "--city", "--language", "--currency", "--symbol"):
        i.add_argument(a, required=True)
    i.add_argument("--postal")
    i.add_argument("--city-local", help="the city as the local shop sites spell it (e.g. in Hebrew)")
    a = sub.add_parser("add-chain")
    a.add_argument("key")
    a.add_argument("--name", required=True)
    a.add_argument("--home", required=True)
    a.add_argument("--name-en")
    a.add_argument("--aliases", default="")
    a.add_argument("--login")
    a.add_argument("--club", action="store_true")
    a.add_argument("--delivers", default="unknown", choices=["yes", "no", "unknown"])
    r = sub.add_parser("remove-chain")
    r.add_argument("key")
    o = ap.parse_args(argv)

    if o.cmd == "path":
        print(data_dir())
    elif o.cmd == "show":
        prof = load_profile()
        if prof is None:
            print(json.dumps({"profile": None, "chains": []}))
            return 1
        print(json.dumps({"data": data_dir(), "profile": prof,
                          "chains": [{k: v for k, v in c.items() if k != "file"} for c in load_chains()]},
                         ensure_ascii=False, indent=1))
    elif o.cmd == "chains":
        print(json.dumps([{k: v for k, v in c.items() if k != "file"} for c in load_chains()], ensure_ascii=False, indent=1))
    elif o.cmd == "check":
        res = check()
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res["ok"] else 1
    elif o.cmd == "set":
        prof = load_profile() or {"version": 1}
        try:
            val = json.loads(o.value)
        except json.JSONDecodeError:
            val = o.value
        if o.key == "area" and isinstance(val, dict):
            val = {k: v for k, v in val.items() if k in ("country", "country_name", "city", "city_local", "postal_code")}
        prof[o.key] = val
        save_profile(prof)
        print(json.dumps(prof, ensure_ascii=False))
    elif o.cmd == "init":
        prof = load_profile() or {"version": 1}
        area = {"country": o.country.upper(), "country_name": o.country_name, "city": o.city,
                "postal_code": o.postal or None}
        if o.city_local:
            area["city_local"] = o.city_local
        prof.update({"version": 1, "area": area,
                     "language": o.language, "currency": o.currency.upper(), "currency_symbol": o.symbol,
                     "researched": dt.date.today().isoformat()})
        prof.setdefault("clubs", [])
        save_profile(prof)
        print(json.dumps(prof, ensure_ascii=False))
    elif o.cmd == "add-chain":
        if not KEY_RE.match(o.key):
            print(f"key must be lowercase latin letters/digits (2-31), got {o.key!r}", file=sys.stderr)
            return 2
        if not o.home.startswith("https://"):
            print("home must be an https URL", file=sys.stderr)
            return 2
        path = os.path.join(chains_dir(), f"{o.key}.md")
        if os.path.exists(path):
            print(f"chain {o.key} already exists: {path}", file=sys.stderr)
            return 2
        os.makedirs(chains_dir(), exist_ok=True)
        aliases = [o.key] + [x.strip() for x in o.aliases.split(",") if x.strip() and x.strip() != o.key]
        with open(path, "w", encoding="utf-8") as f:
            f.write(chain_file_text(o.key, o.name, o.home, o.name_en, aliases, o.login, o.club, o.delivers))
        if o.club:
            prof = load_profile() or {"version": 1}
            clubs = prof.setdefault("clubs", [])
            if o.key not in clubs:
                clubs.append(o.key)
            save_profile(prof)
        print(path)
    elif o.cmd == "remove-chain":
        path = os.path.join(chains_dir(), f"{o.key}.md")
        if not os.path.exists(path):
            print(f"no chain {o.key}", file=sys.stderr)
            return 2
        os.remove(path)
        also = forget_chain(o.key)
        print(json.dumps({"removed": path, "also_cleaned": also,
                          "browser_profile_kept": os.path.join(data_dir(), "browser", o.key)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
