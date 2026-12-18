# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Third-party offline fixtures reserved for the bounded completion check."""
from datetime import date

FRESH = ("starlette", "urllib3", "itsdangerous", "babel", "chardet", "flask")


def exercises(pkg):
    if pkg == "starlette":
        from starlette.routing import Route

        def route():
            return Route("/items/{item:int}", lambda request: None, name="item")

        return [
            (
                "match",
                lambda: route().matches(
                    {"type": "http", "method": "GET", "path": "/items/8"}
                ),
            ),
            ("reverse", lambda: route().url_path_for("item", item=42)),
        ]
    if pkg == "urllib3":
        from urllib3.util import make_headers, parse_url

        return [
            ("url", lambda: parse_url("http://example.invalid:81/a?q=1")),
            (
                "headers",
                lambda: make_headers(accept_encoding=True, user_agent="offline"),
            ),
        ]
    if pkg == "itsdangerous":
        from itsdangerous import URLSafeSerializer

        serializer = URLSafeSerializer("local-fixture")
        value = serializer.dumps({"item": 4})
        return [
            ("dump", lambda: serializer.dumps(["abc", 123])),
            ("load", lambda: serializer.loads(value)),
        ]
    if pkg == "babel":
        from babel.dates import format_date
        from babel.numbers import format_decimal

        return [
            ("number", lambda: format_decimal(12345.6, locale="en_US")),
            ("date", lambda: format_date(date(2024, 2, 29), locale="fr_FR")),
        ]
    if pkg == "chardet":
        from chardet import UniversalDetector, detect

        def chunks():
            detector = UniversalDetector()
            for block in ("bonjour à tous ", "café au lait "):
                detector.feed(block.encode("latin-1"))
            return detector.close()

        return [
            ("single", lambda: detect("你好世界，编码检测".encode())),
            ("incremental", chunks),
        ]
    if pkg == "flask":
        from flask import Flask, jsonify

        def app():
            service = Flask("fixture", static_folder=None)
            service.add_url_rule("/p/<int:k>", "item", lambda k: str(k))
            return service

        def respond():
            with app().app_context():
                return jsonify(name="example", count=2).get_data()

        return [
            ("route", lambda: app().test_client().get("/p/3").get_data()),
            ("response", respond),
        ]
    raise ValueError(pkg)
