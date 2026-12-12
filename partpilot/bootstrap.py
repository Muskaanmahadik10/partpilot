"""First-run setup used by `docker compose up` and the web UI:
generate the seeded raw data if missing, clean it if the clean store is missing, and create the demo accounts.

  python -m partpilot.bootstrap

Demo accounts: if PARTPILOT_DEMO_PASSWORD is set, every demo account uses that one SHARED demo password (a convenience
for a local demo, not for shared access). Otherwise each account gets its own random password, written to
state/demo_credentials.txt (owner-only file permissions where the OS supports them). Passwords are never printed or
logged; only the file path is."""
from __future__ import annotations

import csv
import os
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ensure_data(force: bool = False) -> dict:
    from . import clean, engine
    raw = clean.RAW
    done = {}
    if force or not os.path.exists(os.path.join(raw, "parts_master.csv")):
        sys.path.insert(0, os.path.join(ROOT, "data"))
        import generate
        done["generated"] = generate.write(generate.build()[0], raw)
    if force or done or not os.path.exists(os.path.join(clean.OUT, "clean.pkl")):
        done["cleaned"] = clean.run()["counts"]
        engine.reload()
    return done


def credentials_path():
    from . import engine
    return os.path.join(engine.STATE, "demo_credentials.txt")


def ensure_accounts(csv_path: str | None = None) -> str | None:
    """Create the demo accounts if none exist. Returns the path of the per-account credentials file when random
    passwords were generated, else None. Never returns or prints a password."""
    from . import auth
    if auth.load():
        return None
    csv_path = csv_path or os.path.join(ROOT, "config", "accounts.example.csv")
    shared = os.environ.get("PARTPILOT_DEMO_PASSWORD")
    if shared:
        auth.init_from_csv(csv_path, shared)
        return None
    with open(csv_path, encoding="utf-8-sig") as f:
        names = [r["username"].strip() for r in csv.DictReader(f) if r.get("username")]
    pws = {u: secrets.token_urlsafe(12) for u in names}
    auth.init_from_csv(csv_path, passwords=pws)
    path = credentials_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("# PartPilot demo accounts: one random password per account. Local demo only; delete after use.\n")
        f.writelines(f"{u}\t{pw}\n" for u, pw in pws.items())
    return path


def main():
    done = ensure_data()
    print("data:", done or "already prepared")
    path = ensure_accounts()
    if path:
        print("demo accounts created; per-account passwords are in", path)
    else:
        print("demo accounts: ready")


if __name__ == "__main__":
    main()
