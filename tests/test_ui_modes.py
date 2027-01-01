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
    for name in ("chart.html", "desk_v2.html", "screen.html"):
        assert '/mode.js' in read(name), f"{name} не подключает переключатель режима"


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
    assert 'href="/screen"' in html
    # классика слита с главной: в разметке больше нет ссылки на /classic,
    # а глубокие вкладки живут внутри (#tabDeep)
    assert 'href="/classic"' not in html
    assert 'id="tabDeep"' in html and "renderValidation" in html and "renderPyramid" in html
    assert "v1" not in html.split("</header>")[0]


def test_chart_and_reviews_point_to_single_entry():
    for name in ("chart.html", "reviews.html", "faq.html"):
        html = read(name)
        assert 'href="/desk"' not in html, f"{name} ведёт на старый /desk"
        # классика слита с главной: прямых ссылок на /classic быть не должно
        assert 'href="/classic"' not in html, f"{name} всё ещё ссылается на классику"


def test_language_switch_is_shared():
    js = read("i18n.js")
    assert "localStorage" in js and "ld_lang" in js
    assert '"ru"' in js and '"en"' in js
    assert "data-i18n" in js
    for name in ("chart.html", "desk_v2.html", "screen.html"):
        assert '/i18n.js' in read(name), f"{name} не подключает переключатель языка"


def test_screen_page_markup():
    html = read("screen.html")
    assert "/mode.js" in html
    assert "data-tab=\"signals\"" in html and "data-tab=\"vol\"" in html
    assert "/api/assistant-forecast/latest" in html and "/api/chart" in html
    assert "lotsFor" in html and "quoteToUsd" in html
    assert "data-k=\"atr\"" in html and "data-k=\"spark\"" in html


def test_all_markup_keys_translated():
    """Каждый key из data-i18n* обязан быть в словаре. Пропуск — тихая
    регрессия: на английском останется русская строка или сырой ключ."""
    import re
    keys = set()
    for name in ("chart.html", "desk_v2.html", "screen.html"):
        html = read(name)
        keys.update(re.findall(r'data-i18n(?:-html|-placeholder|-title|-aria)?="([^"]+)"', html))
    js = read("i18n.js")
    missing = sorted(k for k in keys if js.count(f'"{k}"') < 2)
    assert not missing, f"нет перевода ru/en для: {missing}"


def test_chart_renders_projection_layer():
    """Условный слой УСЛ: полый маркер, панель сценариев, dashed линии и легенда.
    Без рендера /api/projection слой выглядел бы мёртвым API."""
    html = read("chart.html")
    assert "/api/projection" in html
    assert 'id="projLayer"' in html and 'id="projection"' in html
    assert "drawProjectionOverlay" in html and "renderProjection" in html
    assert "УСЛ" in html
    assert 'data-i18n="chart.legend.projections"' in html
    assert 'data-i18n="chart.proj.title"' in html


def test_chart_renders_heat_overlay():
    """Heat-слой на графике: горизонтальные полосы плотности касаний H1 и
    переключатель/окно; /api/heat уже отдаёт bins/hot_zones."""
    html = read("chart.html")
    assert "/api/heat" in html and "loadHeat" in html
    assert 'id="heatLayer"' in html and "drawHeatOverlay" in html
    assert 'id="heatOn"' in html and 'id="heatWin"' in html
    assert 'data-i18n="chart.legend.heat"' in html
    assert 'data-i18n="chart.heat.toggle"' in html
    assert 'data-i18n="chart.heat.full"' in html
    js = read("i18n.js")
    for key in ("chart.legend.heat", "chart.heat.toggle", "chart.heat.window",
                "chart.heat.full", "chart.heat.noData"):
        assert js.count(f'"{key}"') == 2


def test_desk_v2_renders_projection_scenarios():
    html = read("desk_v2.html")
    assert "/api/projection" in html
    assert 'id="projList"' in html and "renderProjection" in html
    assert "УСЛ" in html
    assert 'data-i18n="v2.proj.title"' in html
    assert "v2.card.proj" in html


def test_js_literal_translation_keys_exist():
    """JS-вызовы T("key") тоже обязаны иметь пару ru/en; иначе в UI
    покажется сырой ключ (например, пометка «мало данных»)."""
    import re
    keys = set()
    for name in ("desk_v2.html", "chart.html", "screen.html"):
        html = read(name)
        keys.update(k for k in re.findall(r'\bT\("([a-zA-Z0-9_.-]+)"', html)
                    if not k.endswith("."))
    js = read("i18n.js")
    missing = sorted(k for k in keys if js.count(f'"{k}"') < 2)
    assert not missing, f"нет перевода ru/en для JS-ключей: {missing}"


def test_research_page_exposes_m15_panel():
    html = read("research.html")
    assert "/api/research/m15" in html
    assert 'id="m15sym"' in html and 'id="m15out"' in html
    assert "loadM15" in html and "research-only" in html


def test_desk_v2_first_screen_keeps_signals_and_folds_deep_panels():
    """Первый экран — D1/MTF-сигналы, план и свежесть; глубокая валидация
    переехала во вкладку ГЛУБЖЕ, а УСЛ/индикатор свёрнуты по умолчанию."""
    html = read("desk_v2.html")
    assert html.index('id="d1Panel"') < html.index('id="tabDeep"')
    deep = html[html.index('id="tabDeep"'):html.index('id="tabDesk"')]
    assert 'id="d1ScorePanel"' in deep and 'id="d1Score"' in deep
    assert 'data-deep="scorecard"' in html
    assert '<details class="panel fold" id="projP">' in html
    assert '<details class="panel fold" id="indP">' in html
    assert '<details class="panel fold" id="projP" open' not in html
    assert '["#d1Panel", "#mtfPanel"]' in html
