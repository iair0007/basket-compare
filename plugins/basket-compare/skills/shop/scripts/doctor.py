#!/usr/bin/env python3
"""doctor: is everything basket-compare needs in place on this computer? (stdlib only, read-only)

    basket-shop doctor            quick checks (no network, no browser opened)
    basket-shop doctor --browser  also check that the Playwright CLI starts (may download it once, ~1 min)

Prints JSON {"ok", "checks": [{"name", "ok", "detail", "fix"}]} and exits 1 when a required check fails.
`fix` says, in plain words, what to do; the skills turn it into the next step for the user. Never prints personal data
beyond the city that the profile already shows to the user.
"""
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import userdata  # noqa: E402

PKG = os.environ.get("BASKET_COMPARE_PW_CLI", "@playwright/cli@0.1")


def run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def checks(browser=False):
    out = []

    def add(name, ok, detail="", fix=None, required=True):
        out.append({"name": name, "ok": bool(ok), "required": required, "detail": detail, "fix": None if ok else fix})

    v = sys.version_info
    add("python", v >= (3, 9), f"{v.major}.{v.minor}.{v.micro}", "install Python 3.9 or newer (https://python.org)")

    node = shutil.which("node")
    rc, ver = run(["node", "--version"]) if node else (1, "not found")
    major = int(ver.lstrip("v").split(".")[0]) if rc == 0 and ver.lstrip("v")[:1].isdigit() else 0
    add("node", major >= 18, ver, "install Node.js LTS (https://nodejs.org), then open a new terminal")
    add("npx", shutil.which("npx"), shutil.which("npx") or "not found", "npx comes with Node.js: reinstall Node.js LTS")

    for tool in ("basket-browser", "basket-shop"):
        add(f"{tool} on PATH", shutil.which(tool), shutil.which(tool) or "not on PATH",
            f"restart Claude Code after installing the plugin; until then call PLUGIN/bin/{tool}", required=False)

    d = userdata.data_dir()
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".doctor")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        writable = True
    except OSError as e:
        writable, d = False, f"{d}: {e}"
    add("data folder", writable, d, "make the data folder writable, or set BASKET_COMPARE_HOME to another folder")

    prof = userdata.load_profile()
    res = userdata.check(prof)
    area = (prof or {}).get("area") or {}
    add("profile", res["ok"], "; ".join(res["problems"]) or
        f"{area.get('city')}, {area.get('country')} · {prof.get('language')} · {prof.get('currency')}",
        "run the setup skill (/basket-compare:setup)")
    for h in res.get("hints") or []:
        add("profile hint", False, h, "the shop skill fixes this by itself at the next run", required=False)
    if prof and prof.get("researched"):
        try:
            age = (time.time() - time.mktime(time.strptime(prof["researched"], "%Y-%m-%d"))) / 86400
            add("shop list age", age <= 180, f"researched {prof['researched']}",
                "say 'setup' to look for new shops in your area", required=False)
        except ValueError:
            pass

    try:
        import storeapi
        mapping = storeapi.load_mapping()
    except Exception:  # noqa: BLE001 - the doctor must never crash
        mapping = {}
    for c in userdata.load_chains():
        k = c["key"]
        logged = os.path.isdir(os.path.join(userdata.data_dir(), "browser", k))
        a = (mapping.get(k) or {}).get("adapter")
        add(f"chain {k}", logged, ("adapter " + a if a else "no adapter yet (the first run learns one)") +
            ("" if logged else "; browser never opened"),
            f"log in once: /basket-compare:shop-login @{k}", required=False)

    locks = os.path.join(userdata.data_dir(), "locks")
    if os.path.isdir(locks):
        import runlock
        stale = []
        for f in os.listdir(locks):
            try:
                with open(os.path.join(locks, f), encoding="utf-8") as fh:
                    t = json.load(fh).get("time", 0)
            except (OSError, ValueError):
                t = 0
            if time.time() - t > runlock.TTL:
                stale.append(f[:-5])
        add("cart locks", not stale, ", ".join(stale) or "none held",
            "old locks of a closed run; they expire by themselves, or `basket-shop fast release <run folder>`",
            required=False)

    sp = os.path.expanduser("~/.claude/settings.json")
    allow = ((userdata._load_json(sp, {}) or {}).get("permissions") or {}).get("allow") or []
    want = [r for r in ("Bash(basket-browser *)", "Bash(basket-shop *)") if r not in allow]
    add("permissions", not want, "store commands run without asking" if not want else "will ask: " + ", ".join(want),
        "optional: setup step 7 can allow them, so a run does not ask for every store command", required=False)

    if browser and shutil.which("npx"):
        rc, msg = run(["npx", "-y", PKG, "--version"], timeout=180)
        add("playwright cli", rc == 0, msg.splitlines()[-1][:120] if msg else "",
            "check the internet connection and run `npx -y %s --version` once in a terminal" % PKG)
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    cs = checks(browser="--browser" in argv)
    ok = all(c["ok"] for c in cs if c["required"])
    print(json.dumps({"ok": ok, "checks": cs}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
