#!/usr/bin/env python3
"""Report the age of the Tailscale API token from its recorded creation date.

The creation date lives in inventory/group_vars/all/main.yml as
`tailscale_api_token_created`. The weekly token-reminder workflow runs this
script and opens an issue before the token expires.

States:
  ok       age < --rotate-after-days
  due      --rotate-after-days <= age < --expire-days
  expired  age >= --expire-days
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
from pathlib import Path


def created_from_group_vars(path: str) -> datetime.date:
    text = Path(path).read_text(encoding="utf-8")
    match = re.search(
        r'^tailscale_api_token_created:\s*"?([0-9]{4}-[0-9]{2}-[0-9]{2})"?',
        text,
        re.MULTILINE,
    )
    if not match:
        sys.exit(f"tailscale_api_token_created not found in {path}")
    return datetime.date.fromisoformat(match.group(1))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--group-vars", default="inventory/group_vars/all/main.yml"
    )
    parser.add_argument("--created", help="override the creation date (YYYY-MM-DD)")
    parser.add_argument(
        "--rotate-after-days",
        type=int,
        default=75,
        help="age at which rotation is due (default 75)",
    )
    parser.add_argument(
        "--expire-days",
        type=int,
        default=90,
        help="age at which the token is treated as expired (default 90)",
    )
    parser.add_argument("--today", help="override today's date (YYYY-MM-DD)")
    parser.add_argument(
        "--github-output",
        action="store_true",
        help="write state/age/expires to $GITHUB_OUTPUT",
    )
    parser.add_argument(
        "--fail-when-due",
        action="store_true",
        help="exit non-zero when state is due or expired",
    )
    args = parser.parse_args()

    created = (
        datetime.date.fromisoformat(args.created)
        if args.created
        else created_from_group_vars(args.group_vars)
    )
    today = (
        datetime.date.fromisoformat(args.today)
        if args.today
        else datetime.date.today()
    )
    age = (today - created).days
    expires = created + datetime.timedelta(days=args.expire_days)

    if age >= args.expire_days:
        state = "expired"
    elif age >= args.rotate_after_days:
        state = "due"
    else:
        state = "ok"

    print(
        f"Tailscale API token: created {created}, age {age}d, "
        f"expires {expires} (state={state})"
    )

    if args.github_output:
        output = os.environ.get("GITHUB_OUTPUT")
        if not output:
            sys.exit("--github-output requires $GITHUB_OUTPUT")
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"state={state}\n")
            handle.write(f"age={age}\n")
            handle.write(f"expires={expires}\n")

    if args.fail_when_due and state != "ok":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
