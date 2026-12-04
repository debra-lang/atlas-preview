"""Rehearsal with made-up keys and made-up data only. Proves the tools before any real key exists."""
import json, os, secrets, shutil, subprocess, sys, tempfile
from pathlib import Path

H = Path(__file__).resolve().parent
SSL = os.environ["OPENSSL"]
sys.path.insert(0, str(H))
assert not os.environ.get("STATE_KEY") and not os.environ.get("STATE_KEY_2")
OLD, NEW, TEXT = "made-up old key", secrets.token_urlsafe(48), "CANARY-PRIVATE-TEXT"
T = Path(tempfile.mkdtemp(prefix="te-relock-"))
bad = n = 0


def seal(name, data, key, it=None):
    f = T / name
    subprocess.run([SSL, "enc", "-aes-256-cbc", "-pbkdf2", *(["-iter", it] if it else []), "-salt", "-out", str(f), "-pass", "env:K"], input=data, env={**os.environ, "K": key}, check=True)
    return f


def ok(label, cond):
    global bad, n
    n += 1; bad += not cond
    print(("ok    " if cond else "WRONG ") + label)


def run(src, it, dst, old=OLD, new=NEW):
    env = {k: v for k, v in os.environ.items()} | {k: v for k, v in (("STATE_KEY", old), ("STATE_KEY_2", new)) if v}
    return subprocess.run([sys.executable, "-I", str(H / "relock.py"), str(src), it, str(dst)], capture_output=True, text=True, env=env)


def case(label, want, src, it="default", **kw):
    dst = T / f"copy{n}"
    was = src.read_bytes() if src.exists() else None
    p = run(src, it, dst, **kw)
    ok(label, p.stdout == f"RELOCK: {want}\n" and p.stderr == "" and (p.returncode == 0) == (want == "PASS") and dst.exists() == (want == "PASS") and (src.read_bytes() if src.exists() else None) == was)
    return dst


body = json.dumps({"items": [{"id": f"r{i}", "t": TEXT} for i in range(7)]}, ensure_ascii=False).encode()
good = seal("held", body, OLD)
copy = case("the old file (default rounds) is copied under the new key", "PASS", good)
copy2 = case("the staged file (600,000 rounds) is copied under the new key", "PASS", seal("staged", body, OLD, "600000"), "600000")
import owner_drill
owner_drill.SSL = SSL
ok("the owner's saved key opens the copy: 7 records", owner_drill.drill(str(copy), NEW) == 7 and owner_drill.drill(str(copy2), NEW) == 7)
ok("a key with one character wrong does not", owner_drill.drill(str(copy), NEW[:-1] + ("a" if NEW[-1] != "a" else "b")) is None)
ok("the old key does not open the copy", owner_drill.drill(str(copy), OLD) is None)
case("a wrong old key stops it", "FAIL-OLD-KEY", good, old="some other key")
case("a damaged original stops it", "FAIL-OLD-KEY", (lambda f: (f.write_bytes(good.read_bytes()[:-9]), f)[1])(T / "cut"))
case("a missing original stops it", "COULD-NOT-RUN", T / "none")
case("no new key: refused", "REFUSED-NO-KEY", good, new=None)
case("a short new key: refused", "REFUSED-WEAK-OR-SAME-KEY", good, new="short")
case("the same key twice: refused", "REFUSED-WEAK-OR-SAME-KEY", good, old=NEW, new=NEW)
case("content that is not a records file: refused", "FAIL-OLD-KEY", seal("odd", b"[1]", OLD))
p = run(good, "default", copy); ok("an existing copy is never overwritten", p.stdout == "RELOCK: REFUSED-COPY-EXISTS\n" and copy.exists())
wrong = [run(good, "default", T / f"w{i}", old=f"wrong {i}") for i in range(40)]
ok("40 wrong keys: never a pass, never a file, never any text", all(p.returncode == 1 and p.stderr == "" and TEXT not in p.stdout for p in wrong) and not list(T.glob("w[0-9]*")))
# the way back, and a spare: the original still opens with the old key after everything
r = subprocess.run([SSL, "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", str(good), "-pass", "env:K"], capture_output=True, env={**os.environ, "K": OLD})
ok("the way back: the original still opens with the old key, same content", r.returncode == 0 and r.stdout == body)
bk = T / "backup"; shutil.copy2(good, bk); ok("a backup copy is byte-for-byte the same", bk.read_bytes() == good.read_bytes())
ok("no readable private text was left on the disk", not [f for f in T.rglob("*") if f.is_file() and TEXT.encode() in f.read_bytes()])
print(f"REHEARSAL: {'PASS' if not bad else 'FAIL'} ({n - bad} of {n})")
shutil.rmtree(T)
sys.exit(1 if bad else 0)
