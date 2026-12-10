"""Защита write-эндпоинтов: CSRF по Origin и сравнение токена без 500."""

import asyncio
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import webui  # noqa: E402


class _Request:
    def __init__(self, headers: dict, client_host: str = "127.0.0.1"):
        self.method = "POST"
        self.headers = headers
        self.client = types.SimpleNamespace(host=client_host)


async def _next(_request):
    return "OK"


def _guard(request):
    return asyncio.run(webui.guard_writes(request, _next))


def test_same_origin_tunnel_post_allowed():
    """UI через quick-туннель: Origin совпадает с Host, POST должен пройти."""
    req = _Request({"origin": "https://demo.trycloudflare.com",
                    "host": "demo.trycloudflare.com"}, "127.0.0.1")
    assert _guard(req) == "OK"


def test_cross_origin_post_blocked():
    req = _Request({"origin": "https://evil.example",
                    "host": "demo.trycloudflare.com"}, "127.0.0.1")
    result = _guard(req)
    assert result.status_code == 403


def test_local_same_origin_post_allowed():
    req = _Request({"origin": "http://127.0.0.1:8000",
                    "host": "127.0.0.1:8000"})
    assert _guard(req) == "OK"


def test_token_compare_accepts_non_ascii_header(monkeypatch):
    """compare_digest(str, str) бросал TypeError на не-ASCII заголовок."""
    monkeypatch.setenv("LD_API_TOKEN", "секрет")
    assert _guard(_Request({"x-ld-token": "é"})).status_code == 401
    assert _guard(_Request({"x-ld-token": "секрет"})) == "OK"
