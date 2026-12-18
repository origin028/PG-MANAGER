"""Owner's way back in (DATA_BACKEND=firestore): sets a new password for a login, from your own computer.

    gcloud auth application-default login
    cd apps/api
    GOOGLE_CLOUD_PROJECT=originpg python scripts/reset_firestore_password.py admin@originliving.app

Asks for the new password (or type nothing to have a strong one generated). Every session of that login ends.

If an old deploy created a second login with the same email, the script lists them all; run it again with
--user-id for the real one, and sign-in by that email/phone/username goes back to it.

    ... python scripts/reset_firestore_password.py --check

lists the logins that still have a password this product once handed out ("admin", or a resident's own
mobile number). The API already refuses those passwords; the list tells you who needs a new one.
"""
import argparse
import getpass
import os
import secrets
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("ENVIRONMENT", "development")  # this process serves nobody; it needs no API secrets

from app.core.security import verify_password  # noqa: E402
from app.firestore_db import repo  # noqa: E402


def _users() -> list[dict]:
    return [{**s.to_dict(), "id": s.id} for s in repo.db().collection("users").stream()]


def check() -> list[dict]:
    weak = []
    for u in _users():
        guesses = set(repo.KNOWN_DEFAULT_PASSWORDS)
        if u.get("role_name") == "RESIDENT" and u.get("phone"):
            guesses |= {u["phone"], repo.normalize_phone(u["phone"]) or u["phone"]}
        if u.get("is_active") and any(verify_password(g, u.get("password_hash") or "") for g in guesses):
            weak.append(u)
            print(f"  {u['role_name']:<17} {u.get('full_name') or '-':<28} {u.get('email') or 'no email'}  (id {u['id']})")
    print(f"{len(weak)} login(s) still have a handed-out password.")
    return weak


def find(identifier: str) -> list[dict]:
    ident = repo.normalize_identifier(identifier)
    return [u for u in _users() if ident in {repo.normalize_identifier(u[f]) for f in ("email", "phone", "username") if u.get(f)}]


def reset(user: dict, password: str) -> None:
    """New password, sessions ended, and sign-in identifiers pointed back at this account."""
    repo.ensure_password_allowed(user, password)
    repo.set_user_password(user["id"], password)
    repo.clear_attempts(f"login:{user['id']}")
    for ident in filter(None, (user.get("email"), user.get("phone"), user.get("username"))):
        repo.repoint_login(ident, user["id"])
    repo.write_audit("PASSWORD_RESET_BY_SCRIPT", company_id=user.get("company_id"), resource_id=user["id"])


def main() -> None:
    ap = argparse.ArgumentParser(description="Reset a login's password, or check for handed-out passwords.")
    ap.add_argument("identifier", nargs="?", help="the login's email, phone or username")
    ap.add_argument("--user-id", help="which login, when several share the identifier")
    ap.add_argument("--check", action="store_true", help="only list logins with a handed-out password")
    args = ap.parse_args()
    if args.check:
        check()
        return
    if not args.identifier:
        ap.error("give the login's email, phone or username")
    matches = find(args.identifier)
    if args.user_id:
        matches = [u for u in matches if u["id"] == args.user_id]
    if not matches:
        raise SystemExit("No login found with that identifier.")
    if len(matches) > 1:
        print("Several logins share that identifier. Pick the real one and add --user-id:")
        for u in matches:
            company = repo.get_company(u.get("company_id") or "-") or {}
            print(f"  {u['id']}  {u['role_name']}  {u.get('full_name')}  company '{company.get('name')}'  created {u.get('created_at')}")
        raise SystemExit(1)
    user = matches[0]
    password = getpass.getpass(f"New password for {user.get('full_name')} ({user['role_name']}), empty to generate: ")
    if password and (len(password) < 12 or getpass.getpass("Again: ") != password):
        raise SystemExit("Use at least 12 characters, typed the same way twice. Nothing was changed.")
    generated = not password
    password = password or secrets.token_urlsafe(18)
    reset(user, password)
    print("Password changed. Everyone signed in to this account has been signed out.")
    if generated:
        print(f"New password (shown only this once): {password}")


if __name__ == "__main__":
    main()
