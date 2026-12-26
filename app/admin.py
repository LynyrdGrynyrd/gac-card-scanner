"""Command-line admin for when nobody can sign in (or inside Docker).
python -m app.admin create-admin <username> "<Full Name>"      (prompts for password)
python -m app.admin reset-password <username>                     (prompts for password)
python -m app.admin list"""

import sys, getpass
from . import auth, store


def main(a):
    if not a or a[0] not in ("create-admin", "reset-password", "list") or (a[0] != "list" and len(a) < 2):
        print(__doc__)
        return 1
    if a[0] == "list":
        for u in auth.list_users():
            print(u["username"], u["role"], "active" if u["active"] else "inactive", u["display"])
        return 0
    if a[0] == "reset-password":
        u = auth.db().execute("SELECT id, username, active FROM users WHERE username=?", (a[1].strip(),)).fetchone()
        if not u:
            print("No such user.")
            return 1
        if not u["active"]:  # 2026-12: a reset used to switch the account back on, without a word
            print("This account is deactivated and stays that way. An admin can reactivate it in Admin > Reviewers.")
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
    else:  # the same steps as Reset password in Admin (auth.edit_user); auth.login lifts the wrong-password lock
        with auth.db() as c:
            c.execute("UPDATE users SET pw=?, must_change=1 WHERE id=?", (auth.hash_pw(pw), u["id"]))
            c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        print("Password reset. Anyone still signed in to this account was signed out.")
        auth.alog(u["username"], "password reset via command line")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except store.NewerDatabase as e:
        sys.exit(str(e))
