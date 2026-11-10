#!/usr/bin/env python3
"""
Standalone Storage Retention & Proof Expiry Runner
(TASK-LIFECYCLE-CLEANUP / FIX 2 - RELIABLE CLEANUP EXECUTION)

Can be executed directly via cron, systemd timer, or administrative task:
python scripts/run_storage_retention.py [--dry-run]
"""

import os
import sys
import json
import argparse
import logging
import urllib.request
import urllib.error
from datetime import datetime, timezone

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("StorageRetentionRunner")


def main():
    parser = argparse.ArgumentParser(description="LUNARIS Storage Retention Runner")
    parser.add_argument("--dry-run", action="store_true", help="Inspect eligible files without deleting")
    args = parser.parse_args()

    logger.info(f"Starting Storage Retention lifecycle run (dry_run={args.dry_run})...")

    api_url = (
        os.environ.get("WEB_URL")
        or os.environ.get("NEXT_PUBLIC_APP_URL")
        or "https://www.lunaris-guild.online"
    ).rstrip("/")
    endpoint = f"{api_url}/api/admin/maintenance/storage-retention"
    cron_secret = os.environ.get("CRON_SECRET", "")

    if not cron_secret:
        logger.error("[Storage Maintenance Runner] CRON_SECRET environment variable is missing. Cannot authorize.")
        sys.exit(1)

    payload = json.dumps({"dryRun": args.dry_run, "source": "standalone_cli_runner"}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {cron_secret}",
            "Content-Type": "application/json"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            logger.info("Storage Retention run succeeded:")
            logger.info(json.dumps(data.get("result", {}), indent=2))
            sys.exit(0)
    except urllib.error.HTTPError as e:
        logger.error(f"[Storage Maintenance Runner] HTTP {e.code}: {e.read().decode('utf-8')}")
        sys.exit(1)
    except Exception as e:
        logger.error(f"[Storage Maintenance Runner] Execution error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
