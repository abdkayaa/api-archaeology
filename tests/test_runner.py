import unittest
import urllib.error

from harvest.runner import (
    Budget,
    BudgetExceeded,
    Response,
    ResilientClient,
    RetryExhausted,
    TokenBucket,
)


class FakeTransport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def send(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def client(transport, **kwargs):
    slept = []
    kwargs.setdefault("sleep", slept.append)
    kwargs.setdefault("rate_per_host", 1_000)
    kwargs.setdefault("burst_per_host", 1_000)
    return ResilientClient(transport=transport, **kwargs), slept


class RetryTest(unittest.TestCase):
    def test_retry_after_is_honoured(self):
        transport = FakeTransport(
            [
                Response(429, {"retry-after": "2"}, b""),
                Response(200, {}, b'{"ok": true}'),
            ]
        )
        http, slept = client(transport, retries=2)

        response = http.request("GET", "https://api.example.com/v1/items")

        self.assertEqual(response.status, 200)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(slept, [2.0])

    def test_post_is_not_retried_by_default(self):
        transport = FakeTransport([Response(500, {}, b"")])
        http, slept = client(transport, retries=3)

        with self.assertRaises(RetryExhausted):
            http.request("POST", "https://api.example.com/v1/orders", body=b"{}")

        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(slept, [])

    def test_explicit_idempotent_post_is_retried(self):
        transport = FakeTransport([Response(503, {}, b""), Response(201, {}, b"{}")])
        http, slept = client(transport, retries=1)

        response = http.request(
            "POST",
            "https://api.example.com/v1/orders",
            body=b"{}",
            idempotent=True,
        )

        self.assertEqual(response.status, 201)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(len(slept), 1)

    def test_retries_network_error_for_get(self):
        transport = FakeTransport(
            [urllib.error.URLError("offline"), Response(200, {}, b"{}")]
        )
        http, _ = client(transport, retries=1)

        self.assertEqual(http.request("GET", "https://api.example.com/v1/me").status, 200)

    def test_network_error_on_post_propagates_immediately(self):
        transport = FakeTransport([urllib.error.URLError("offline")])
        http, _ = client(transport, retries=3)

        with self.assertRaises(urllib.error.URLError):
            http.request("POST", "https://api.example.com/v1/orders")

        self.assertEqual(len(transport.calls), 1)

    def test_budget_stops_before_the_network(self):
        transport = FakeTransport([Response(200, {}, b"{}"), Response(200, {}, b"{}")])
        http, _ = client(transport, budget=Budget(1))

        http.request("GET", "https://api.example.com/v1/one")
        with self.assertRaises(BudgetExceeded):
            http.request("GET", "https://api.example.com/v1/two")

        self.assertEqual(len(transport.calls), 1)


class TokenBucketTest(unittest.TestCase):
    def test_sleeps_for_the_missing_token(self):
        now = [0.0]
        slept = []

        def clock():
            return now[0]

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds

        bucket = TokenBucket(rate=2, burst=1, clock=clock, sleep=sleep)
        bucket.acquire()
        bucket.acquire()

        self.assertEqual(slept, [0.5])

    def test_rejects_bad_rate(self):
        with self.assertRaises(ValueError):
            TokenBucket(rate=0)


if __name__ == "__main__":
    unittest.main()
