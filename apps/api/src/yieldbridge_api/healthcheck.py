from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def main() -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/api/v1/health/ready", timeout=3) as response:
            body = json.load(response)
            return 0 if response.status == 200 and body.get("status") == "ok" else 1
    except (OSError, urllib.error.URLError, ValueError):
        return 1


if __name__ == "__main__":
    sys.exit(main())

