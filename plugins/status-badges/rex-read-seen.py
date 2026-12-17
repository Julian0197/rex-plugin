#!/usr/bin/env python3
"""Read live Rex read-receipts and last focused session from cfprefsd."""
import json
import plistlib
import subprocess
import sys
from datetime import datetime, timezone


def main() -> int:
    try:
        raw = subprocess.check_output(
            ["defaults", "export", "com.superlogical.rex", "-"],
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
        data = plistlib.loads(raw)
    except Exception:
        # A failed export must not replace a good shared cache with an empty one.
        return 1

    lfs = data.get("Workspace.lastFocusedSession")
    if isinstance(lfs, bytes):
        try:
            sid = json.loads(lfs.decode("utf-8")).get("sessionID", "")
            if sid:
                print(f"FOCUSED\t{sid}")
        except Exception:
            pass

    seen = data.get("Workspace.programActivitySeen") or {}
    receipts = seen.get("receipts") or []
    latest = {}
    for item in receipts:
        if not isinstance(item, dict):
            continue
        bid = item.get("block")
        dt = item.get("date")
        if not bid or not isinstance(dt, datetime):
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
        prev = latest.get(bid)
        if prev is None or ts > prev:
            latest[bid] = ts

    for bid, ts in latest.items():
        print(f"RECEIPT\t{bid}\t{ts:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
