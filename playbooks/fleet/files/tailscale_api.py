#!/usr/bin/env python3
"""Idempotent Tailscale API helper for the infrastructure playbooks.

Commands:
  validate     --policy FILE
  apply-policy --policy FILE [--tailnet -] [--check]
  apply-tags   --host NAME --tags tag:a,tag:b [--tailnet -] [--check]
  ensure-routes --host NAME --routes 192.168.1.0/24 [--tailnet -] [--check]

The API token is read from TAILSCALE_API_TOKEN. Set TAILSCALE_API_CHECK=1 or
pass --check for a dry run. Only the standard library is used; the script runs
on the Ansible controller.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import urllib.error
import urllib.request

API = "https://api.tailscale.com/api/v2"


def api_token() -> str:
    token = os.environ.get("TAILSCALE_API_TOKEN", "")
    if not token:
        sys.exit("TAILSCALE_API_TOKEN is not set")
    return token


def api_request(
    method: str,
    path: str,
    *,
    body: str | None = None,
    content_type: str | None = None,
    accept: str = "application/json",
) -> tuple[str, object]:
    data = body.encode("utf-8") if isinstance(body, str) else None
    request = urllib.request.Request(API + path, data=data, method=method)
    request.add_header("Authorization", f"Bearer {api_token()}")
    request.add_header("Accept", accept)
    if content_type:
        request.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8"), response.headers
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        sys.exit(f"{method} {path} failed: HTTP {error.code}: {detail}")
    except urllib.error.URLError as error:
        sys.exit(f"{method} {path} failed: {error.reason}")


def strip_hujson(text: str) -> str:
    """Strip HuJSON comments and trailing commas so json.loads can parse it."""
    out: list[str] = []
    i = 0
    in_string = False
    escaped = False
    while i < len(text):
        char = text[i]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            i += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            i += 1
            continue
        if char == "/" and i + 1 < len(text) and text[i + 1] == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        if char == "/" and i + 1 < len(text) and text[i + 1] == "*":
            i += 2
            while i + 1 < len(text) and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(char)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def parse_hujson(text: str) -> object:
    return json.loads(strip_hujson(text))


def is_check(args: argparse.Namespace) -> bool:
    return bool(args.check) or os.environ.get("TAILSCALE_API_CHECK") == "1"


def get_devices(tailnet: str) -> list[dict]:
    body, _ = api_request("GET", f"/tailnet/{tailnet}/devices")
    return json.loads(body).get("devices", [])


def find_device(tailnet: str, host: str) -> dict:
    host_lower = host.lower()
    matches = []
    for device in get_devices(tailnet):
        hostname = (device.get("hostname") or "").lower()
        name = (device.get("name") or "").split(".")[0].lower()
        if host_lower in (hostname, name):
            matches.append(device)
    if not matches:
        sys.exit(f"device {host!r} not found in tailnet {tailnet!r}")
    if len(matches) > 1:
        ids = ", ".join(str(device.get("id")) for device in matches)
        sys.exit(f"device {host!r} is ambiguous ({ids})")
    return matches[0]


def parse_list(value: str) -> list[str]:
    return sorted({item.strip() for item in value.split(",") if item.strip()})


def command_validate(args: argparse.Namespace) -> None:
    with open(args.policy, encoding="utf-8") as handle:
        parse_hujson(handle.read())
    print("valid")


def command_apply_policy(args: argparse.Namespace) -> None:
    with open(args.policy, encoding="utf-8") as handle:
        desired_text = handle.read()
    desired = parse_hujson(desired_text)

    current_text, _ = api_request(
        "GET", f"/tailnet/{args.tailnet}/acl", accept="application/hujson"
    )
    current = parse_hujson(current_text)

    if current == desired:
        print("unchanged")
        return
    if is_check(args):
        print("would-change")
        return

    api_request(
        "POST",
        f"/tailnet/{args.tailnet}/acl",
        body=desired_text,
        content_type="application/hujson",
    )
    print("changed")


def command_diff_policy(args: argparse.Namespace) -> None:
    with open(args.policy, encoding="utf-8") as handle:
        desired = parse_hujson(handle.read())
    current_text, _ = api_request(
        "GET", f"/tailnet/{args.tailnet}/acl", accept="application/hujson"
    )
    current = parse_hujson(current_text)

    live = json.dumps(current, indent=2, sort_keys=True).splitlines()
    want = json.dumps(desired, indent=2, sort_keys=True).splitlines()
    for line in difflib.unified_diff(
        live, want, fromfile="live", tofile=args.policy, lineterm=""
    ):
        print(line)


def command_apply_tags(args: argparse.Namespace) -> None:
    desired = parse_list(args.tags)
    if not desired:
        sys.exit("--tags must not be empty")

    device = find_device(args.tailnet, args.host)
    current = sorted(set(device.get("tags") or []))

    if current == desired:
        print("unchanged")
        return
    if is_check(args):
        print("would-change")
        return

    api_request(
        "POST",
        f"/device/{device['id']}/tags",
        body=json.dumps({"tags": desired}),
        content_type="application/json",
    )
    print("changed")


def command_ensure_routes(args: argparse.Namespace) -> None:
    desired = set(parse_list(args.routes))
    if not desired:
        sys.exit("--routes must not be empty")

    device = find_device(args.tailnet, args.host)
    body, _ = api_request("GET", f"/device/{device['id']}/routes")
    current = set(json.loads(body).get("enabledRoutes") or [])
    merged = sorted(current | desired)

    if current == set(merged):
        print("unchanged")
        return
    if is_check(args):
        print("would-change")
        return

    api_request(
        "POST",
        f"/device/{device['id']}/routes",
        body=json.dumps({"routes": merged}),
        content_type="application/json",
    )
    print("changed")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="parse a HuJSON policy file")
    validate.add_argument("--policy", required=True)
    validate.set_defaults(func=command_validate)

    policy = subparsers.add_parser("apply-policy", help="apply the tailnet policy")
    policy.add_argument("--policy", required=True)
    policy.add_argument("--tailnet", default="-")
    policy.add_argument("--check", action="store_true")
    policy.set_defaults(func=command_apply_policy)

    diff = subparsers.add_parser("diff-policy", help="show the live-vs-desired policy diff")
    diff.add_argument("--policy", required=True)
    diff.add_argument("--tailnet", default="-")
    diff.set_defaults(func=command_diff_policy)

    tags = subparsers.add_parser("apply-tags", help="set a device's tags")
    tags.add_argument("--host", required=True)
    tags.add_argument("--tags", required=True)
    tags.add_argument("--tailnet", default="-")
    tags.add_argument("--check", action="store_true")
    tags.set_defaults(func=command_apply_tags)

    routes = subparsers.add_parser("ensure-routes", help="enable advertised routes")
    routes.add_argument("--host", required=True)
    routes.add_argument("--routes", required=True)
    routes.add_argument("--tailnet", default="-")
    routes.add_argument("--check", action="store_true")
    routes.set_defaults(func=command_ensure_routes)

    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
