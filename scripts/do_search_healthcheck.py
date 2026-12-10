#!/usr/bin/env python3
"""Fail a local health probe when the search archive or its coverage is unavailable."""

import argparse
import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def read_json(url, host):
    request = Request(url, headers={"Host": host, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=8) as response:
            return json.load(response)
    except HTTPError as exc:
        try:
            reason = json.load(exc).get("state", "http_error")
        except (ValueError, AttributeError):
            reason = "http_error"
        raise SystemExit(f"DO search unavailable: HTTP {exc.code} ({reason})") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--host", required=True)
    parser.add_argument("--cve", required=True, type=int)
    args = parser.parse_args()
    base = args.url.rstrip("/")
    coverage = read_json(f"{base}/estado", args.host)
    if coverage.get("state") != "current":
        raise SystemExit(f"DO search coverage: {coverage.get('state')}")
    params = urlencode({"q":args.cve,"format":"json"})
    found = read_json(f"{base}?{params}", args.host)
    if found.get("error") or not any(row.get("cve")==args.cve for row in found.get("results", [])):
        raise SystemExit(f"DO search did not find reference CVE {args.cve}")
    print(f"DO search verified through {coverage['through']} with CVE {args.cve}")


if __name__ == "__main__":
    main()
