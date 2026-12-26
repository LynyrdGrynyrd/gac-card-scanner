"""Command-line admin for when nobody can sign in (or inside Docker).
python -m app.admin create-admin <username> "<Full Name>"      (prompts for password)
python -m app.admin reset-password <username>                     (prompts for password)
python -m app.admin list"""

import sys, getpass
from . import auth, recovery, store


def main(a):
    if not a or a[0] not in ("create-admin", "reset-password", "list") or (a[0] != "list" and len(a) < 2):
        print(__doc__)
        return 1
    if a[0] == "list":
        for u in auth.list_users():
            print(u["username"], u["role"], "active" if u["active"] else "inactive", u["display"])
        return 0
    if a[0] == "reset-password":
        try:
            recovery.account(a[1])  # said before a password is asked for
        except ValueError as e:
            print(e)
            print("If no admin can sign in, make a new one with create-admin.")
            return 1
    pw = getpass.getpass("New password (10+ characters): ")
    if pw != getpass.getpass("Repeat: "):
        print("Passwords differ.")
        return 1
    problem = auth.pw_problem(pw)
    if problem:
        print(problem)
        return 1
    if a[0] == "create-admin":
        try:
            auth.create_user(a[1], a[2] if len(a) > 2 else a[1], pw, "admin")
        except ValueError as e:
            print(e)
            return 1
        print("Admin created.")
    else:
        recovery.reset_password(a[1], pw, "via command line")
        print("Password reset. Anyone still signed in to this account was signed out.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except store.NewerDatabase as e:
        sys.exit(str(e))
