"""Validate the public nginx WebSocket boundary without printing credentials."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            values[name] = value
    return values


def bearer_and_ticket(base_url: str, password: str) -> tuple[str, str]:
    with httpx.Client(base_url=base_url, timeout=10) as client:
        login = client.post("/api/v1/auth/login", json={"username": "operator", "password": password})
        login.raise_for_status()
        token = login.json()["access_token"]
        issued = client.post("/api/v1/auth/ws-ticket", json={}, headers={"Authorization": f"Bearer {token}"})
        issued.raise_for_status()
        payload = issued.json()
        if set(payload) != {"ticket", "expires_in"} or payload["expires_in"] != 60:
            raise AssertionError("WebSocket ticket contract changed")
        return token, payload["ticket"]


def issue_ticket(base_url: str, bearer: str) -> str:
    with httpx.Client(base_url=base_url, timeout=10) as client:
        response = client.post("/api/v1/auth/ws-ticket", json={}, headers={"Authorization": f"Bearer {bearer}"})
        response.raise_for_status()
        return response.json()["ticket"]


def ws_url(base_url: str, ticket: str) -> str:
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/api/v1/ws?ticket={quote(ticket, safe='')}"


async def expect_rejected(uri: str, *, close_code: int | None = None) -> None:
    try:
        async with websockets.connect(uri, open_timeout=10) as socket:
            await socket.recv()
    except InvalidStatus:
        if close_code is not None:
            raise AssertionError("expected an accepted WebSocket followed by a protocol close")
        return
    except ConnectionClosed as error:
        if close_code is not None and error.code != close_code:
            raise AssertionError(f"expected WebSocket close {close_code}, received {error.code}") from error
        return
    raise AssertionError("credential replay unexpectedly left a WebSocket open")


async def validate(base_url: str, password: str) -> None:
    bearer, ticket = bearer_and_ticket(base_url, password)
    uri = ws_url(base_url, ticket)
    async with websockets.connect(uri, open_timeout=10) as socket:
        await socket.send(json.dumps({
            "type": "subscribe", "channels": ["factory.SIM-FAB-01.stations"],
            "last_event_cursor": "origin",
        }, separators=(",", ":")))
        message = json.loads(await asyncio.wait_for(socket.recv(), timeout=12))
        if message.get("type") not in {"station.updated", "heartbeat", "resync_required"}:
            raise AssertionError("public stream returned an unexpected message type")
        if message.get("simulated") is not True:
            raise AssertionError("public stream message was not labeled simulated")

    await expect_rejected(uri)

    forbidden_ticket = issue_ticket(base_url, bearer)
    try:
        async with websockets.connect(ws_url(base_url, forbidden_ticket), open_timeout=10) as socket:
            await socket.send(json.dumps({"type": "subscribe", "channels": ["private.truth"], "last_event_cursor": None}))
            await socket.recv()
    except ConnectionClosed as error:
        if error.code != 4403:
            raise AssertionError(f"expected forbidden-channel close 4403, received {error.code}") from error
    else:
        raise AssertionError("private channel subscription was not rejected")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:4173")
    parser.add_argument("--env-file", type=Path, default=Path(__file__).parents[1] / ".env")
    args = parser.parse_args()
    password = read_env(args.env_file).get("AUTH_DEMO_PASSWORD", "")
    if len(password) < 8:
        raise RuntimeError("AUTH_DEMO_PASSWORD is not configured")
    asyncio.run(validate(args.base_url, password))
    print("Stage 5 public WebSocket: PASS")
    print("  nginx upgrade and simulated message: PASS")
    print("  one-use ticket replay denial: PASS")
    print("  private channel denial: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
