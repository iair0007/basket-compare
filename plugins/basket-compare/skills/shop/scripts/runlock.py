"""runlock: one run at a time per supermarket cart.

Two /shop runs (two chats) share the same browser windows and the same carts: each one's clean-up removes the other's
products, and both read totals the other is changing. A run claims each chain with a file DATA/locks/<chain>.json
{"run", "time"}. The claim is renewed by every command of that run, given back by the report, and expires after TTL
(a run that was closed halfway). Stdlib only.
"""
import json
import os
import time

import userdata

TTL = 30 * 60


def _path(chain):
    return os.path.join(userdata.data_dir(), "locks", f"{chain}.json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _claim(path, run, now):
    """Create the lock file; False when someone else created it first."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"run": run, "time": now}, f)
    return True


def acquire(run, chains, force=False, now=None):
    """Claim all `chains` for `run`. Returns {} on success, else {chain: {"run", "minutes_ago"}} and claims nothing."""
    run, now = os.path.abspath(run), time.time() if now is None else now
    busy, taken = {}, []
    for c in chains:
        path = _path(c)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if _claim(path, run, now):
            taken.append(c)
            continue
        cur = _read(path) or {}
        age = now - (cur.get("time") or 0)
        if cur.get("run") == run or force or age > TTL:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"run": run, "time": now}, f)
        else:
            busy[c] = {"run": cur.get("run"), "minutes_ago": int(age // 60)}
    if busy:
        for c in taken:
            os.remove(_path(c))
    return busy


def release(run):
    """Give back every chain `run` holds. Returns their names."""
    run, out = os.path.abspath(run), []
    d = os.path.join(userdata.data_dir(), "locks")
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if (_read(os.path.join(d, f)) or {}).get("run") == run:
            os.remove(os.path.join(d, f))
            out.append(f[:-5])
    return out


def message(busy):
    return ("another run is using these carts: " +
            ", ".join(f"{c} (run {v['run']}, active {v['minutes_ago']} min ago)" for c, v in busy.items()) +
            ". Two runs on one cart remove each other's products and compare wrong totals. Wait for it to finish. "
            "Only if the user says that run is closed: repeat the command with --force.")
