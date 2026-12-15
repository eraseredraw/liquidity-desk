"""Один вход: / — решение, /classic — глубокий дашборд, старые адреса — редирект.

Маршруты проверяются вызовом функций напрямую: TestClient требует httpx2,
которого в окружении нет, а поведение здесь — отдать страницу или RedirectResponse.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import webui  # noqa: E402


def body(resp):
    return resp.body.decode("utf-8")


def test_root_is_decision_page():
    page = body(webui.index())
    assert 'id="hero"' in page and "ld_journal_v2" in page
    assert "СКРИНЕР" in page and "КЛАССИКА" in page


def test_classic_is_deep_dashboard():
    page = body(webui.classic())
    assert 'id="tabs"' in page and "Парсер новостей" in page


def test_old_addresses_redirect_to_root():
    for route in (webui.desk_v2, webui.desk):
        resp = route()
        assert resp.status_code == 307
        assert resp.headers["location"] == "/"


def test_tv_redirects_to_classic():
    resp = webui.tradingview()
    assert resp.status_code == 307
    assert resp.headers["location"] == "/classic"


def test_screen_page():
    page = body(webui.screen_page())
    assert 'id="rows"' in page and "/api/assistant-forecast/latest" in page
