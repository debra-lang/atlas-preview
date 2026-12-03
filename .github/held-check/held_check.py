"""Does the encrypted held-records file pass Release 2's own check? Prints one fixed word and nothing else.

Refuses to start if any network is reachable, before it looks at the key. Decrypts in memory only: the plaintext is never on a disk and never
in a message. Uses the release's own reader and rule (engine/state_files.py), not a copy of them. Writes nothing. The key reaches OpenSSL through its
environment, never a command line."""
import os, resource, socket, subprocess, sys
from pathlib import Path


def answer(enc):
    if [n for _, n in socket.if_nameindex()] != ["lo"]:
        return "REFUSED-NETWORK"
    key = os.environ.pop("STATE_KEY", "")
    if not key:
        return "REFUSED-NO-KEY"
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))          # a crash can never leave the plaintext behind
    if not Path(enc).is_file():
        return "REFUSED-NO-FILE"
    p = subprocess.run(["/usr/bin/openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", enc, "-pass", "env:STATE_KEY"],   # as weekly.yml opens it
                       capture_output=True, env={"STATE_KEY": key})
    if p.returncode != 0:
        return "FAIL-DECRYPT"
    if p.stdout.startswith(b"\xef\xbb\xbf"):
        return "FAIL-ENCODING"                                 # the engine refuses a byte-order mark on this file
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))
    import state_files
    fd = os.memfd_create("held", os.MFD_CLOEXEC)               # memory only, so the release's own reader can open it
    try:
        with os.fdopen(os.dup(fd), "wb") as f:
            f.write(p.stdout)
        try:
            data = state_files.read(f"/proc/self/fd/{fd}")
        except state_files.DamagedFile as e:
            return "FAIL-ENCODING" if "not UTF-8" in str(e) else "FAIL-JSON"
        return "FAIL-SHAPE" if state_files.OPTIONAL["data/review-queue/held.json"](data) else "PASS"
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        word = answer(sys.argv[1])
    except BaseException:                                      # no traceback can ever reach the public log
        word = "COULD-NOT-RUN"
    print("HELD-STORE-CHECK: " + word)
    sys.exit(0 if word == "PASS" else 1)
