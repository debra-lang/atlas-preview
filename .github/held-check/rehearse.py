"""Proves held_check.py on made-up stores with a made-up key, on the same machine, before the real key is ever involved.
Each case must print exactly its one fixed line: no record text, no key, nothing on the error channel."""
import os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEY, SECRET_TEXT = "made-up-rehearsal-key", "CANARY-PRIVATE-TEXT"
assert not os.environ.get("STATE_KEY"), "the rehearsal must run without the real key"
CHECK = ["/usr/bin/python3", "-I", "-S", "-B", str(HERE / "held_check.py")]
SEALED = ["sudo", "--preserve-env=STATE_KEY", "unshare", "--net", "--", "setpriv", f"--reuid={os.getuid()}", f"--regid={os.getgid()}", "--clear-groups", "--"]
tmp = Path(tempfile.mkdtemp())
bad = 0


def seal(name, data, key=KEY):
    out = tmp / name
    subprocess.run(["/usr/bin/openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-out", str(out), "-pass", "env:STATE_KEY"], input=data, env={"STATE_KEY": key}, check=True)
    return out


def case(label, enc, want, key=KEY, sealed=True):
    global bad
    env = {"PATH": os.environ["PATH"], **({"STATE_KEY": key} if key else {})}
    before = enc.read_bytes() if enc.exists() else None
    p = subprocess.run((SEALED if sealed else []) + CHECK + [str(enc)], capture_output=True, text=True, env=env)
    same = (enc.read_bytes() if enc.exists() else None) == before
    ok = p.stdout == f"HELD-STORE-CHECK: {want}\n" and p.stderr == "" and (p.returncode == 0) == (want == "PASS") and same
    bad += not ok
    print(("ok    " if ok else "WRONG ") + label + ("" if ok else f" (exit {p.returncode}, {len(p.stdout)} and {len(p.stderr)} characters)"), flush=True)


T = SECRET_TEXT.encode()
good = seal("good", b'{"items": [{"item": {"id": "x", "title": "' + T + b'"}, "reason": "y"}]}')
case("a sound store passes", good, "PASS")
case("an empty store passes", seal("empty", b'{"items": []}'), "PASS")
who = subprocess.run(SEALED + ["/usr/bin/id", "-u"], capture_output=True, text=True, env={"PATH": os.environ["PATH"], "STATE_KEY": KEY})
bad += who.stdout.strip() != str(os.getuid()) or who.stdout.strip() == "0" or who.stderr != ""
print(("ok    " if who.stdout.strip() == str(os.getuid()) != "0" and not who.stderr else "WRONG ") + "the sealed step runs without administrator rights", flush=True)
case("with the network on, it refuses before using the key", good, "REFUSED-NETWORK", sealed=False)
case("with no key, it refuses", good, "REFUSED-NO-KEY", key=None)
case("a missing file is refused", tmp / "absent", "REFUSED-NO-FILE")
case("damaged: the encrypted file is cut short", (lambda f: (f.write_bytes(good.read_bytes()[:-7]), f)[1])(tmp / "cut"), "FAIL-DECRYPT")
case("damaged: not an encrypted file", (lambda f: (f.write_bytes(b"plain " + T), f)[1])(tmp / "plain"), "FAIL-DECRYPT")
case("damaged: not JSON", seal("j1", b'{"items": [' + T), "FAIL-JSON")
case("damaged: a key appears twice", seal("j2", b'{"items": [{"a": "' + T + b'"}], "items": []}'), "FAIL-JSON")
case("damaged: NaN", seal("j3", b'{"items": [{"a": NaN, "b": "' + T + b'"}]}'), "FAIL-JSON")
case("damaged: a number too large", seal("j4", b'{"items": [{"a": 1e999}]}'), "FAIL-JSON")
case("damaged: not UTF-8", seal("e1", b'{"items": ["\xff' + T + b'"]}'), "FAIL-ENCODING")
case("damaged: a byte-order mark", seal("e2", b'\xef\xbb\xbf{"items": []}'), "FAIL-ENCODING")
case("wrong shape: a list", seal("s1", b'["' + T + b'"]'), "FAIL-SHAPE")
case("wrong shape: no items", seal("s2", b'{"held": "' + T + b'"}'), "FAIL-SHAPE")
case("wrong shape: items is not a list", seal("s3", b'{"items": {"a": "' + T + b'"}}'), "FAIL-SHAPE")
case("wrong shape: an entry is not an object", seal("s4", b'{"items": [{}, "' + T + b'"]}'), "FAIL-SHAPE")
wrong = [subprocess.run(SEALED + CHECK + [str(good)], capture_output=True, text=True, env={"PATH": os.environ["PATH"], "STATE_KEY": f"wrong-{i}"}) for i in range(12)]
ok = all(p.returncode == 1 and p.stderr == "" and p.stdout.strip() in ("HELD-STORE-CHECK: FAIL-DECRYPT", "HELD-STORE-CHECK: FAIL-ENCODING", "HELD-STORE-CHECK: FAIL-JSON") for p in wrong)
bad += not ok
print(("ok    " if ok else "WRONG ") + "12 wrong keys: never a pass, never any text", flush=True)
left = [f for f in Path("/tmp").rglob("*") if f.is_file() and os.access(f, os.R_OK) and tmp not in f.parents and f.stat().st_size < 5_000_000 and T in f.read_bytes()]
bad += bool(left)
print(("ok    " if not left else "WRONG ") + "no decrypted text was left on the disk", flush=True)
print("REHEARSAL: " + ("PASS" if not bad else f"{bad} WRONG"))
sys.exit(1 if bad else 0)
