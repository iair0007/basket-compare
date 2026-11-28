"""basket-browser wrapper: argument building, safety checks, output paths. Uses a fake `npx`, no real browser."""
import json
import os
import stat
import subprocess
import sys

BIN = os.path.join(os.path.dirname(__file__), "..", "bin", "basket-browser")

FAKE_NPX = """#!/bin/sh
# Log the call, answer `list` with the sessions in $FAKE_OPEN, everything else with a snapshot link.
echo "$PWD|$*" >> "$FAKE_LOG"
case "$*" in
  *"--json list"*) printf '{"browsers": [%s]}' "$FAKE_OPEN" ;;
  *) echo "- [Snapshot](.playwright-cli/page-1.yml)" ;;
esac
"""


def run(tmp_path, *args, open_sessions="", with_npx=True):
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    if with_npx:
        npx = bindir / "npx"
        npx.write_text(FAKE_NPX)
        npx.chmod(npx.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, BASKET_COMPARE_HOME=str(tmp_path / "data"), FAKE_LOG=str(tmp_path / "log"),
               FAKE_OPEN=open_sessions, PATH=str(bindir) + (":/usr/bin:/bin" if with_npx else ""))
    p = subprocess.run([sys.executable, BIN, *args], env=env, capture_output=True, text=True)
    log = (tmp_path / "log").read_text().splitlines() if (tmp_path / "log").exists() else []
    return p, log


def test_open_new_session_uses_profile_and_headed(tmp_path):
    p, log = run(tmp_path, "tesco", "open", "https://www.tesco.com")
    assert p.returncode == 0
    call = log[-1]
    workdir, args = call.split("|")
    assert workdir.endswith(os.path.join("data", "browser-work"))
    assert "-s=bc-tesco open https://www.tesco.com --headed" in args
    assert "--profile=" + str(tmp_path / "data" / "browser" / "tesco") in args
    assert (tmp_path / "data" / "browser" / "tesco").is_dir()
    # snapshot link made absolute
    assert os.path.join(workdir, ".playwright-cli/page-1.yml") in p.stdout


def test_open_existing_session_navigates(tmp_path):
    p, log = run(tmp_path, "tesco", "open", "https://x.test", open_sessions='{"name": "bc-tesco", "status": "open"}')
    assert p.returncode == 0
    assert log[-1].split("|")[1].endswith("-s=bc-tesco goto https://x.test")


def test_passthrough_command(tmp_path):
    p, log = run(tmp_path, "asda", "click", "e12")
    assert log[-1].split("|")[1].endswith("-s=bc-asda click e12")


def test_list_shows_only_chain_sessions(tmp_path):
    p, _ = run(tmp_path, "list", open_sessions='{"name": "bc-tesco", "status": "open"}, {"name": "other", "status": "open"}')
    assert json.loads(p.stdout) == {"open": ["tesco"]}


def test_rejects_bad_key_and_blocked_commands(tmp_path):
    p, log = run(tmp_path, "../x", "snapshot")
    assert p.returncode == 2 and "bad chain key" in p.stderr
    p, log = run(tmp_path, "tesco", "delete-data")
    assert p.returncode == 2 and "not allowed" in p.stderr and not log


def test_missing_npx(tmp_path):
    p, _ = run(tmp_path, "tesco", "snapshot", with_npx=False)
    assert p.returncode == 2 and "Node.js" in p.stderr
