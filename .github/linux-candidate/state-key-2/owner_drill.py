"""For the owner, on the owner's PC. Paste the new key from the password manager (nothing shows while you paste). It opens the locked copy in memory and prints PASS or FAIL and the number of records. Nothing is saved.
Usage: owner_drill.py <copy.enc>"""
import getpass, json, os, subprocess, sys

SSL = os.environ.get("OPENSSL") or r"C:\Program Files\Git\usr\bin\openssl.exe"


def drill(path, key):
    p = subprocess.run([SSL, "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-in", path, "-pass", "env:K"], capture_output=True, env={**os.environ, "K": key})
    try:
        return len(json.loads(p.stdout.decode("utf-8"))["items"]) if p.returncode == 0 else None
    except Exception:
        return None


if __name__ == "__main__":
    n = drill(sys.argv[1], getpass.getpass("Paste the new key, then press Enter: ").strip())
    print("PASS: your saved key opens the file. Records inside: %d" % n if n is not None else "FAIL: this key does not open the file. Stop and tell Claude.")
    sys.exit(0 if n is not None else 1)
