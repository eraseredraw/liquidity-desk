"""Два режима интерфейса: «Просто» (по умолчанию) и «Детально».

Проверяем разметку, а не рендер: страницы должны подключать общий
переключатель и парные метки .simple-only / .detail-only. Если метка
пропадёт, режим «Просто» перестанет что-либо скрывать — это тихая
регрессия, которую глазами на телефоне можно не заметить.
"""

from pathlib import Path

ROOT = Path(__file__).parent.parent
WEB = ROOT / "web"


def read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def test_mode_script_is_shared():
    js = read("mode.js")
    assert 'data-mode="simple"' in js
    assert ".detail-only" in js and ".simple-only" in js
    assert "localStorage" in js


def test_pages_include_mode_toggle():
    for name in ("desk.html", "chart.html"):
        assert '/mode.js' in read(name), f"{name} не подключает переключатель режима"


def test_desk_simple_mode_markup():
    html = read("desk.html")
    assert 'id="intro"' in html and 'class="panel simple-only" id="intro"' in html
    assert 'class="detail-only"' in html
    assert "trendWord" in html and "trendColor" in html
    assert 'table class="detail-only"' in html


def test_chart_simple_mode_markup():
    html = read("chart.html")
    assert html.count('class="detail-only"') >= 2
    assert 'class="simple-only note"' in html


def test_v2_page_markup():
    html = read("desk_v2.html")
    assert "/mode.js" in html
    assert "lotsFor" in html and "ld_journal_v2" in html
    assert 'id="hero"' in html and 'id="planList"' in html
    assert "quoteToUsd" in html
