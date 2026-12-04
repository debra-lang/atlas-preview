"""Locks a copy of one private file with the NEW key. The original file is only read. Prints one fixed word; never a key, never any content.

Opens the original with the old key (STATE_KEY), locks the same bytes with the new key (STATE_KEY_2), then proves four things before it keeps the copy:
the new key opens the copy; the bytes are identical; the old key does not open the copy; the original is unchanged. Plaintext stays in memory only.
Usage: relock.py <original.enc> <iterations of the original, or default> <copy.enc>"""
import hmac, json, os, subprocess, sys
from pathlib import Path

SSL, ITER = os.environ.get("OPENSSL", "/usr/bin/openssl"), "600000"


def ssl(args, data, key):
    return subprocess.run([SSL, "enc", "-aes-256-cbc", "-pbkdf2", *args, "-pass", "env:K"], input=data, capture_output=True, env={**{k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT")}, "K": key})


def is_store(data):
    try:
        d = json.loads(data.decode("utf-8"))
        return isinstance(d, dict) and isinstance(d.get("items"), list)
    except Exception:
        return False


def relock(src, it, dst):
    old, new = os.environ.pop("STATE_KEY", ""), os.environ.pop("STATE_KEY_2", "")
    if not old or not new:
        return "REFUSED-NO-KEY"
    if old == new or len(new) < 32 or len(set(new)) < 12:
        return "REFUSED-WEAK-OR-SAME-KEY"
    if os.path.exists(dst):
        return "REFUSED-COPY-EXISTS"
    before = Path(src).read_bytes()
    n = [] if it == "default" else ["-iter", it]
    p = ssl(["-d", *n], before, old)
    if p.returncode or not is_store(p.stdout):
        return "FAIL-OLD-KEY"
    q = ssl(["-salt", "-iter", ITER], p.stdout, new)
    if q.returncode or not q.stdout.startswith(b"Salted__"):
        return "FAIL-LOCK"
    r = ssl(["-d", "-iter", ITER], q.stdout, new)
    if r.returncode or not hmac.compare_digest(r.stdout, p.stdout):
        return "FAIL-NOT-IDENTICAL"
    s = ssl(["-d", "-iter", ITER], q.stdout, old)
    if s.returncode == 0 and is_store(s.stdout):
        return "FAIL-OLD-KEY-OPENS-COPY"
    if Path(src).read_bytes() != before:
        return "FAIL-ORIGINAL-CHANGED"
    Path(dst).write_bytes(q.stdout)
    return "PASS" if Path(dst).read_bytes() == q.stdout else "FAIL-WRITE"


if __name__ == "__main__":
    try:
        word = relock(*sys.argv[1:4])
    except BaseException:
        word = "COULD-NOT-RUN"
    print("RELOCK: " + word)
    sys.exit(0 if word == "PASS" else 1)
