#!/usr/bin/env python3
"""Tests for the NMS client using a fake transport and fake clock (no network)."""

from __future__ import annotations

import base64
import json
import unittest

from helpers import ROOT  # noqa: F401  (ensures repo root on sys.path)

from notam_scan.nms_client import NmsClient, NmsError


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


def token_body(token="tok1", expires_in="1799"):
    return json.dumps({"access_token": token, "expires_in": expires_in}).encode()


def ok_body(location="VHHH"):
    return json.dumps({"status": "Success", "data": {"geojson": [], "location": location}}).encode()


class Transport:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        return self.handler(method, url, headers, body)

    def count(self, method=None, path_part=None):
        return sum(
            1
            for call in self.calls
            if (method is None or call["method"] == method) and (path_part is None or path_part in call["url"])
        )


def make_client(handler, clock=None, **kwargs):
    clock = clock or Clock()
    transport = Transport(handler)
    client = NmsClient("https://nms.example.test", "id", "secret", transport=transport, sleep=clock.sleep, monotonic=clock.monotonic, **kwargs)
    return client, transport, clock


class NmsClientTests(unittest.TestCase):
    def test_token_reused_and_requests_throttled(self):
        clock = Clock()

        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, token_body()
            return 200, {}, ok_body()

        client, transport, _ = make_client(handler, clock, min_interval=4.0)
        self.assertEqual(client.get_notams("VHHH")["status"], "Success")
        self.assertEqual(client.get_notams("VHHK")["status"], "Success")
        self.assertEqual(transport.count("POST", "/v1/auth/token"), 1)
        self.assertEqual(transport.count("GET", "/nmsapi/v1/notams"), 2)
        self.assertGreaterEqual(sum(clock.sleeps), 4.0)
        get_calls = [c for c in transport.calls if c["method"] == "GET"]
        self.assertEqual(get_calls[0]["headers"]["nmsResponseFormat"], "GEOJSON")
        self.assertEqual(get_calls[0]["headers"]["Authorization"], "Bearer tok1")
        self.assertIn("location=VHHH", get_calls[0]["url"])
        self.assertIn("location=VHHK", get_calls[1]["url"])
        expected_basic = base64.b64encode(b"id:secret").decode()
        post = [c for c in transport.calls if c["method"] == "POST"][0]
        self.assertEqual(post["headers"]["Authorization"], "Basic " + expected_basic)
        self.assertEqual(post["body"], b"grant_type=client_credentials")

    def test_retries_on_429_then_succeeds(self):
        state = {"notams": 0}

        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, token_body()
            state["notams"] += 1
            if state["notams"] == 1:
                return 429, {"retry-after": "1"}, b"{}"
            return 200, {}, ok_body()

        client, transport, clock = make_client(handler, min_interval=1.0, backoff_base=2.0)
        self.assertEqual(client.get_notams("VHHH")["status"], "Success")
        self.assertEqual(transport.count("GET"), 2)
        self.assertIn(2.0, clock.sleeps)

    def test_retry_after_header_honoured(self):
        state = {"notams": 0}

        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, token_body()
            state["notams"] += 1
            if state["notams"] == 1:
                return 429, {"retry-after": "7"}, b"{}"
            return 200, {}, ok_body()

        client, _transport, clock = make_client(handler, min_interval=1.0, backoff_base=2.0)
        client.get_notams("VHHH")
        self.assertIn(7.0, clock.sleeps)

    def test_refreshes_token_once_on_401(self):
        tokens = iter([token_body("tok1"), token_body("tok2")])
        state = {"notams": 0}

        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, next(tokens)
            state["notams"] += 1
            if headers.get("Authorization") == "Bearer tok1":
                return 401, {}, b"{}"
            return 200, {}, ok_body()

        client, transport, _clock = make_client(handler, min_interval=0.0)
        self.assertEqual(client.get_notams("VHHH")["status"], "Success")
        self.assertEqual(transport.count("POST", "/v1/auth/token"), 2)
        get_calls = [c for c in transport.calls if c["method"] == "GET"]
        self.assertEqual([c["headers"]["Authorization"] for c in get_calls], ["Bearer tok1", "Bearer tok2"])

    def test_exhausted_retries_raise(self):
        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, token_body()
            return 503, {}, b"unavailable"

        client, transport, clock = make_client(handler, min_interval=0.0, max_retries=2, backoff_base=2.0)
        with self.assertRaises(NmsError) as ctx:
            client.get_notams("VHHH")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(transport.count("GET"), 3)
        self.assertEqual(clock.sleeps, [2.0, 4.0])

    def test_non_retryable_status_raises(self):
        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, token_body()
            return 400, {}, b"bad request"

        client, transport, _clock = make_client(handler, min_interval=0.0)
        with self.assertRaises(NmsError) as ctx:
            client.get_notams("VHHH")
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(transport.count("GET"), 1)

    def test_token_failure_raises(self):
        def handler(method, url, headers, body):
            return 401, {}, b'{"error": "invalid_client"}'

        client, _transport, _clock = make_client(handler)
        with self.assertRaises(NmsError) as ctx:
            client.get_notams("VHHH")
        self.assertEqual(ctx.exception.status, 401)

    def test_token_expiry_triggers_refresh(self):
        clock = Clock()
        state = {"posts": 0}

        def handler(method, url, headers, body):
            if method == "POST":
                state["posts"] += 1
                return 200, {}, token_body("tok%d" % state["posts"], expires_in="120")
            return 200, {}, ok_body()

        client, transport, _ = make_client(handler, clock, min_interval=0.0, token_skew=60.0)
        client.get_notams("VHHH")
        clock.t += 61.0  # token expires at 60s (120 - 60 skew)
        client.get_notams("VHHH")
        self.assertEqual(transport.count("POST"), 2)

    def test_invalid_json_raises(self):
        def handler(method, url, headers, body):
            if method == "POST":
                return 200, {}, token_body()
            return 200, {}, b"<html>not json"

        client, _transport, _clock = make_client(handler, min_interval=0.0)
        with self.assertRaises(NmsError):
            client.get_notams("VHHH")


if __name__ == "__main__":
    unittest.main()
