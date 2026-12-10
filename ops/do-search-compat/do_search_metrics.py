#!/usr/bin/env python3
"""Read confirmed legacy checkout status and update anonymous funnel totals."""

import argparse
from pathlib import Path

from do_search_route import reconcile_legacy


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("projection", type=Path)
    args = parser.parse_args()
    total = reconcile_legacy(args.metrics, args.projection)
    if total:
        print(f"{total} active Diario Oficial signups reconciled")
