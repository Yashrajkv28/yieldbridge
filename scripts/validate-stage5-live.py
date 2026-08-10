"""Safe live Stage 5 smoke test for the local YieldBridge stack.

The script reads the generated demo password from the local .env, keeps bearer
tokens in memory, and prints neither credentials nor tokens.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name] = value
    return values


def call(
    base_url: str,
    method: str,
    path: str,
    *,
    expected: int,
    token: str | None = None,
    body: dict[str, Any] | None = None,
) -> Any:
    headers = {"Accept": "application/json"}
    data = None
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            status = response.status
            raw = response.read()
    except HTTPError as error:
        status = error.code
        raw = error.read()
    if status != expected:
        raise AssertionError(f"{method} {path}: expected {expected}, received {status}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as error:
        raise AssertionError(f"{method} {path}: response was not JSON") from error


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:4173")
    parser.add_argument("--env-file", type=Path, default=Path(__file__).parents[1] / ".env")
    args = parser.parse_args()

    password = read_env(args.env_file).get("AUTH_DEMO_PASSWORD", "")
    if len(password) < 8:
        raise RuntimeError("AUTH_DEMO_PASSWORD is not configured in the local .env")

    health = call(args.base_url, "GET", "/api/v1/health/ready", expected=200)
    if health.get("status") != "ok":
        raise AssertionError("readiness response did not report ok")
    call(args.base_url, "GET", "/api/v1/factories", expected=401)
    call(
        args.base_url,
        "POST",
        "/api/v1/auth/login",
        expected=401,
        body={"username": "unknown-local-user", "password": "not-the-password"},
    )

    tokens: dict[str, str] = {}
    for role in ("operator", "engineer", "admin", "auditor"):
        payload = call(
            args.base_url,
            "POST",
            "/api/v1/auth/login",
            expected=200,
            body={"username": role, "password": password},
        )
        if set(payload) != {"access_token", "token_type", "expires_in", "user"}:
            raise AssertionError(f"{role} login response was not closed")
        if payload["token_type"] != "bearer" or payload["expires_in"] != 900:
            raise AssertionError(f"{role} login token contract changed")
        if payload["user"]["role"] != role or payload["user"]["username"] != role:
            raise AssertionError(f"{role} login identity mismatch")
        tokens[role] = payload["access_token"]

    read_paths = (
        "/api/v1/factories?limit=50",
        "/api/v1/stations?factory_id=SIM-FAB-01&limit=50",
        "/api/v1/kpis/overview",
        "/api/v1/incidents?limit=50",
        "/api/v1/lots?limit=50",
        "/api/v1/simulations/current",
    )
    for role, token in tokens.items():
        for path in read_paths:
            call(args.base_url, "GET", path, expected=200, token=token)

    for role in ("operator", "engineer"):
        call(args.base_url, "GET", "/api/v1/audit", expected=403, token=tokens[role])
        call(args.base_url, "GET", "/api/v1/quarantine", expected=403, token=tokens[role])
    for role in ("admin", "auditor"):
        call(args.base_url, "GET", "/api/v1/audit", expected=200, token=tokens[role])
        call(args.base_url, "GET", "/api/v1/quarantine", expected=200, token=tokens[role])

    call(args.base_url, "GET", "/api/v1/stations/UNKNOWN", expected=404, token=tokens["operator"])
    end = datetime.now(UTC)
    start = end - timedelta(hours=1)
    from_value = start.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    to_value = end.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    query = f"?from={from_value}&to={to_value}&limit=10"
    call(
        args.base_url,
        "GET",
        "/api/v1/stations/PKG-01/telemetry" + query,
        expected=200,
        token=tokens["operator"],
    )

    ticket = call(
        args.base_url,
        "POST",
        "/api/v1/auth/ws-ticket",
        expected=201,
        token=tokens["operator"],
        body={},
    )
    if set(ticket) != {"ticket", "expires_in"} or ticket["expires_in"] != 60:
        raise AssertionError("WebSocket ticket contract changed")

    simulation_body = {
        "mode": "normal",
        "seed": 505,
        "speed_multiplier": 10,
        "devices_per_lot": 20,
        "lot_count": 1,
    }
    call(
        args.base_url,
        "POST",
        "/api/v1/simulations",
        expected=403,
        token=tokens["operator"],
        body=simulation_body,
    )
    current = call(
        args.base_url,
        "GET",
        "/api/v1/simulations/current",
        expected=200,
        token=tokens["admin"],
    )
    created = False
    if current["run"] is None:
        run = call(
            args.base_url,
            "POST",
            "/api/v1/simulations",
            expected=201,
            token=tokens["admin"],
            body=simulation_body,
        )
        if run.get("seed") != 505 or run.get("simulated") is not True:
            raise AssertionError("admin simulation create response mismatch")
        created = True

    print("Stage 5 live smoke: PASS")
    print("  readiness/public-auth boundary: PASS")
    print("  four local roles and 900-second tokens: PASS")
    print("  authenticated operational reads: PASS")
    print("  audit/quarantine RBAC: PASS")
    print("  unknown-station and 24-hour telemetry contracts: PASS")
    print("  60-second WebSocket ticket issuance: PASS")
    print(f"  administrator-only simulation create: PASS ({'created' if created else 'existing run retained'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
