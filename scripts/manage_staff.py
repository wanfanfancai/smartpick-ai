"""Provision a staff account or disable it and revoke its sessions."""

import argparse
import getpass
import re
import warnings

from backend.core.access import password_hash
from backend.core.migrations import migrate
from backend.core.repository import db, query, stores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("username")
    create.add_argument("role", choices=("clerk", "manager", "knowledge_admin"))
    create.add_argument("scope", type=int)
    disable = commands.add_parser("disable")
    disable.add_argument("username")
    args = parser.parse_args()
    username = args.username.lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,64}", username):
        parser.error("username must contain 3 to 64 letters, digits, dots, underscores or hyphens")
    if args.command == "create":
        scopes = len(stores) // 2 if args.role == "knowledge_admin" else len(stores)
        if not 0 <= args.scope < scopes:
            parser.error("invalid merchant or store scope")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Password: ")
                confirmation = getpass.getpass("Confirm password: ")
        except (getpass.GetPassWarning, EOFError):
            parser.error("use an interactive terminal with hidden password input")
        if not 12 <= len(password) <= 128 or password != confirmation:
            parser.error("password must contain 12 to 128 characters and match")
        encoded = password_hash(password)
    migrate()
    with db.begin() as conn:
        if args.command == "create":
            affected = query(
                conn,
                """insert into staff_accounts(username,password,role,scope)
                values(:u,:p,:r,:s) on conflict(username) do nothing""",
                u=username,
                p=encoded,
                r=args.role,
                s=args.scope,
            ).rowcount
            if not affected:
                parser.exit(1, "account already exists\n")
        else:
            if not query(
                conn, "update staff_accounts set active=0 where username=:u", u=username
            ).rowcount:
                parser.exit(1, "account not found\n")
            query(conn, "delete from staff_sessions where username=:u", u=username)
    print(f"{args.command}: {username}")


if __name__ == "__main__":
    main()
