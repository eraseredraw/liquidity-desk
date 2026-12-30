"""Один вход: / — решение И глубокие вкладки (классика слита с главной).

Маршруты проверяются вызовом функций напрямую: TestClient требует httpx2,
которого в окружении нет, а поведение здесь — отдать страницу или RedirectResponse.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.webui as webui  # noqa: E402


def body(resp):
    return resp.body.decode("utf-8")


def test_root_is_decision_page():
    page = body(webui.index())
    assert 'id="hero"' in page and "ld_journal_v2" in page
    assert "СКРИНЕР" in page
    # классика слита с главной: глубокие вкладки внутри, ссылки на /classic нет
    assert 'id="tabDeep"' in page and "КЛАССИКА" not in page


def test_classic_redirects_to_root():
    """Старые закладки /classic ведут на единую главную."""
    resp = webui.classic()
    assert resp.status_code == 307
    assert resp.headers["location"] == "/"


def test_old_addresses_redirect_to_root():
    for route in (webui.desk_v2, webui.desk):
        resp = route()
        assert resp.status_code == 307
        assert resp.headers["location"] == "/"


def test_tv_redirects_to_root():
    resp = webui.tradingview()
    assert resp.status_code == 307
    assert resp.headers["location"] == "/"


def test_screen_page():
    page = body(webui.screen_page())
    assert 'id="rows"' in page and "/api/assistant-forecast/latest" in page


def test_diagnostics_page_is_readonly_view_of_diagnostic_apis():
    resp = webui.diagnostics_page()
    page = body(resp)
    assert resp.headers["cache-control"] == "no-store"
    for needle in ("/api/provider-capabilities", "/api/metrics",
                   "/api/lifecycle-comparison", "/api/cross-source",
                   "/api/market-calendar", "/api/shadow-mode",
                   "/api/signal-registry", "/api/venue-specs",
                   'id="cap"', 'id="metrics"', 'id="compare"', 'id="cross"',
                   'id="calendar"', 'id="ledgers"',
                   "production_change_allowed=false"):
        assert needle in page
