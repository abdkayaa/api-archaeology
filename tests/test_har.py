import json
import unittest

from harvest.har import build_model, load_har, template_path
from harvest.report import render_json, render_markdown


def entry(
    method,
    url,
    *,
    status=200,
    request_headers=None,
    query_string=None,
    post_data=None,
    response_json=None,
    response_headers=None,
    mime="application/json",
):
    content = {"mimeType": mime}
    if response_json is not None:
        content["text"] = json.dumps(response_json)
    return {
        "request": {
            "method": method,
            "url": url,
            "headers": request_headers or [],
            "queryString": query_string or [],
            "postData": post_data or {},
        },
        "response": {
            "status": status,
            "headers": response_headers or [],
            "content": content,
        },
    }


class TemplatePathTest(unittest.TestCase):
    def test_identifiers_collapse(self):
        cases = {
            "/v1/products/123": "/v1/products/{id}",
            "/v1/orders/3f2504e0-4f89-11d3-9a0c-0305e82c3301": "/v1/orders/{uuid}",
            "/v1/files/deadbeefdeadbeefdead": "/v1/files/{hash}",
            "/v1/users/a@b.com": "/v1/users/{email}",
            "/v1/products/": "/v1/products",
            "/": "/",
            "/v1/products/42/variants": "/v1/products/{id}/variants",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(template_path(raw), expected)


class BuildModelTest(unittest.TestCase):
    def test_groups_by_template_and_keeps_no_values(self):
        entries = [
            entry(
                "GET",
                "https://api.example.com/v1/products/1?token=SECRET-ONE&page=2",
                request_headers=[{"name": "Authorization", "value": "Bearer SECRET-BEARER"}],
                response_json={"items": [], "total": 120},
            ),
            entry(
                "GET",
                "https://api.example.com/v1/products/2?token=SECRET-TWO&page=3",
                request_headers=[{"name": "Authorization", "value": "Bearer SECRET-BEARER"}],
                response_json={"items": [{"id": 2}], "total": 120},
            ),
        ]

        model = build_model(entries)
        self.assertEqual(len(model), 1)
        endpoint = model[0]
        self.assertEqual(endpoint.calls, 2)
        self.assertEqual(endpoint.path, "/v1/products/{id}")
        self.assertEqual(endpoint.statuses[200], 2)
        self.assertEqual(endpoint.query_keys, {"token", "page"})
        self.assertEqual(endpoint.sensitive_query_keys, {"token"})
        self.assertEqual(endpoint.auth.most_common(1)[0][0], "bearer")
        self.assertEqual(endpoint.response_keys, {"items", "total"})

        serialized = json.dumps(endpoint.as_dict())
        self.assertNotIn("SECRET-ONE", serialized)
        self.assertNotIn("SECRET-TWO", serialized)
        self.assertNotIn("SECRET-BEARER", serialized)

    def test_request_body_keeps_keys_only(self):
        entries = [
            entry(
                "POST",
                "https://api.example.com/v1/login",
                status=201,
                post_data={
                    "mimeType": "application/json",
                    "text": json.dumps({"email": "person@example.com", "password": "hunter2"}),
                },
                response_json={"token": "never-store-this"},
            )
        ]

        model = build_model(entries)
        self.assertEqual(model[0].request_keys, {"email", "password"})
        self.assertEqual(model[0].response_keys, {"token"})
        serialized = json.dumps(render_json(model, source="capture.har", request_count=1))
        self.assertNotIn("hunter2", serialized)
        self.assertNotIn("never-store-this", serialized)
        self.assertNotIn("person@example.com", serialized)

    def test_skips_non_http_entries_and_filters_hosts(self):
        entries = [
            entry("GET", "chrome-extension://abc/panel.html"),
            entry("GET", "https://api.example.com/v1/me"),
            entry("GET", "https://cdn.example.com/app.js", mime="text/javascript"),
        ]
        model = build_model(entries, keep_hosts={"api.example.com"})
        self.assertEqual([(item.host, item.path) for item in model], [("api.example.com", "/v1/me")])

    def test_cookie_auth(self):
        entries = [
            entry(
                "GET",
                "https://app.example.com/dashboard",
                request_headers=[{"name": "Cookie", "value": "session=abc"}],
                mime="text/html",
            )
        ]
        model = build_model(entries)
        self.assertEqual(model[0].auth.most_common(1)[0][0], "cookie")

    def test_markdown_mentions_endpoints_and_sensitive_keys(self):
        model = build_model(
            [
                entry(
                    "GET",
                    "https://api.example.com/v1/items?access_token=SECRET",
                    response_json={"items": []},
                )
            ]
        )
        markdown = render_markdown(model, source="capture.har", request_count=1)
        self.assertIn("`/v1/items`", markdown)
        self.assertIn("Credentials in query strings", markdown)
        self.assertNotIn("SECRET", markdown)


class LoadHarTest(unittest.TestCase):
    def test_rejects_non_har(self):
        with self.assertRaises(ValueError):
            load_har("examples/sample.har.missing")

    def test_reads_sample_capture(self):
        entries = load_har("examples/sample.har")
        self.assertGreaterEqual(len(entries), 4)
        model = build_model(entries)
        paths = {item.path for item in model}
        self.assertIn("/v1/products/{id}", paths)
        self.assertIn("/v1/orders/{uuid}", paths)
        serialized = json.dumps(render_json(model, source="sample.har", request_count=len(entries)))
        self.assertNotIn("SECRET", serialized)


if __name__ == "__main__":
    unittest.main()
