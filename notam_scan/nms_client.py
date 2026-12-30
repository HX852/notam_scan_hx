#!/usr/bin/env python3
"""Minimal client for the FAA NMS-API (OAuth2 client credentials + NOTAM query).

Purpose: authenticate once, reuse the bearer token, throttle requests and retry
transient failures so the build can fetch many locations reliably.

Usage:
    client = NmsClient(base_url, client_id, client_secret)
    raw = client.get_notams("VHHH")
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Mapping, Optional

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class NmsError(Exception):
    """Raised when the NMS API cannot satisfy a request."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def default_transport(method: str, url: str, headers: Mapping[str, str], body: Optional[bytes], timeout: float = 45.0):
    """Perform one HTTP request and return (status, lower-case headers, body bytes).

    HTTP error statuses are returned, not raised. Network failures raise NmsError.
    """
    req = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NmsError(f"network error: {exc}") from exc


class NmsClient:
    def __init__(
        self,
        base_url: str,
        client_id: str,
        client_secret: str,
        *,
        min_interval: float = 4.0,
        max_retries: int = 3,
        backoff_base: float = 2.0,
        transport: Optional[Callable] = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        token_skew: float = 60.0,
    ):
        if not base_url or not client_id or not client_secret:
            raise ValueError("base_url, client_id and client_secret are required")
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self._transport = transport or default_transport
        self._sleep = sleep
        self._monotonic = monotonic
        self._token_skew = token_skew
        self._token: Optional[str] = None
        self._token_expires_at = 0.0
        self._last_request_at: Optional[float] = None

    # -- auth -----------------------------------------------------------------
    def get_token(self, force: bool = False) -> str:
        now = self._monotonic()
        if not force and self._token and now < self._token_expires_at:
            return self._token
        creds = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode("ascii")
        status, _headers, body = self._transport(
            "POST",
            f"{self.base_url}/v1/auth/token",
            {
                "Authorization": f"Basic {creds}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            b"grant_type=client_credentials",
        )
        if status != 200:
            raise NmsError(f"token request failed: HTTP {status}", status)
        try:
            payload = json.loads(body)
            token = payload["access_token"]
            expires_in = float(payload.get("expires_in", 1799))
        except (ValueError, KeyError, TypeError) as exc:
            raise NmsError(f"unexpected token response: {exc}") from exc
        self._token = token
        self._token_expires_at = self._monotonic() + max(expires_in - self._token_skew, 0.0)
        return token

    # -- throttling -----------------------------------------------------------
    def _throttle(self) -> None:
        if self._last_request_at is not None and self.min_interval > 0:
            wait = self.min_interval - (self._monotonic() - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = self._monotonic()

    # -- NOTAM query ----------------------------------------------------------
    def get_notams(self, location: str) -> dict:
        query = urllib.parse.urlencode({"location": location})
        url = f"{self.base_url}/nmsapi/v1/notams?{query}"
        attempt = 0
        refreshed_token = False
        while True:
            token = self.get_token()
            self._throttle()
            status, headers, body = self._transport(
                "GET",
                url,
                {
                    "Authorization": f"Bearer {token}",
                    "nmsResponseFormat": "GEOJSON",
                    "Accept": "application/json",
                },
                None,
            )
            if status == 200:
                try:
                    return json.loads(body)
                except ValueError as exc:
                    raise NmsError(f"invalid JSON for {location}: {exc}") from exc
            if status == 401 and not refreshed_token:
                refreshed_token = True
                self.get_token(force=True)
                continue
            if status in RETRYABLE_STATUSES and attempt < self.max_retries:
                delay = self.backoff_base * (2 ** attempt)
                retry_after = headers.get("retry-after") if headers else None
                if retry_after:
                    try:
                        delay = max(delay, float(retry_after))
                    except ValueError:
                        pass
                attempt += 1
                self._sleep(delay)
                continue
            raise NmsError(f"NMS request for {location} failed: HTTP {status}", status)
