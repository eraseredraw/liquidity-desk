"""Защита write-эндпоинтов: CSRF, токен и Basic-auth для публичного туннеля."""

import asyncio
import base64
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.webui as webui  # noqa: E402


class _Request:
    def __init__(self, headers: dict, client_host: str = "127.0.0.1",
                 path: str = "/desk"):
        self.method = "POST"
        self.headers = headers
        self.client = types.SimpleNamespace(host=client_host)
        self.url = types.SimpleNamespace(path=path)


async def _next(_request):
    return "OK"


def _guard(request):
    return asyncio.run(webui.guard_writes(request, _next))


def _guard_basic(request):
    return asyncio.run(webui.guard_basic_auth(request, _next))


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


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


def test_basic_auth_off_by_default(monkeypatch):
    monkeypatch.delenv("LD_UI_USER", raising=False)
    monkeypatch.delenv("LD_UI_PASS", raising=False)
    assert _guard_basic(_Request({})) == "OK"


def test_basic_auth_blocks_anonymous_and_wrong_credentials(monkeypatch):
    monkeypatch.setenv("LD_UI_USER", "ld")
    monkeypatch.setenv("LD_UI_PASS", "сложный-пароль")
    result = _guard_basic(_Request({}))
    assert result.status_code == 401
    assert result.headers["www-authenticate"].startswith("Basic ")
    assert _guard_basic(_Request({"authorization": _basic("ld", "нет")})).status_code == 401
    assert _guard_basic(_Request({"authorization": "Basic !!!"})).status_code == 401


def test_basic_auth_accepts_credentials_and_covers_health(monkeypatch):
    monkeypatch.setenv("LD_UI_USER", "ld")
    monkeypatch.setenv("LD_UI_PASS", "сложный-пароль")
    req = _Request({"authorization": _basic("ld", "сложный-пароль")})
    assert _guard_basic(req) == "OK"
    health = _Request({}, path="/api/health")
    assert _guard_basic(health).status_code == 401
