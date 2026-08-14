#!/usr/bin/env python3
"""List and review locally registered doctor accounts."""

from __future__ import annotations

import argparse
from pathlib import Path

from gastromas_api.auth import normalize_username
from gastromas_api.repository import Repository


def list_doctors(repository: Repository) -> int:
    with repository.connect() as connection:
        rows = connection.execute(
            """SELECT a.username, d.display_name, d.license_number,
                      d.department_code, d.title, d.verification_status,
                      d.accepting_cases
               FROM doctor_profiles d
               JOIN accounts a ON a.id = d.account_id
               ORDER BY d.created_at, a.username_normalized"""
        ).fetchall()
    print("username\tdisplay_name\tlicense\tdepartment\ttitle\tstatus\taccepting")
    for row in rows:
        print("\t".join((
            str(row["username"]), str(row["display_name"]),
            str(row["license_number"]), str(row["department_code"]),
            str(row["title"]), str(row["verification_status"]),
            "yes" if row["accepting_cases"] else "no",
        )))
    return len(rows)


def review_doctor(repository: Repository, username: str, decision: str) -> None:
    account = repository.find_account_by_username(normalize_username(username))
    if account is None or account.role != "doctor":
        raise SystemExit(f"doctor account not found: {username}")
    profile = repository.review_doctor_account(
        account.id, verification_status=decision,  # type: ignore[arg-type]
    )
    print(
        f"reviewed username={account.username} status={profile.verification_status} "
        f"accepting={'yes' if profile.accepting_cases else 'no'}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Manage hospital review state for local doctor accounts.",
    )
    parser.add_argument("--database", type=Path, required=True)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list")
    for decision in ("approve", "reject"):
        command = subparsers.add_parser(decision)
        command.add_argument("username")
    args = parser.parse_args()
    repository = Repository(args.database.expanduser().resolve())
    if args.command == "list":
        list_doctors(repository)
        return
    review_doctor(
        repository, args.username,
        "approved" if args.command == "approve" else "rejected",
    )


if __name__ == "__main__":
    main()
