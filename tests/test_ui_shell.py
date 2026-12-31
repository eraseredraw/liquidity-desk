"""F11: каркас UI — общие токены, компоненты и shell.js (B1 + B9).

Приёмка F11: дублей :root нет, тесты зелёные. Эти тесты фиксируют:
- палитра, места B5, радиусы, отступы и тип живут только в web/tokens.css;
- общие блоки и стили B1/B9 — в web/components.css без root-переменных;
- ни одна HTML-страница не объявляет :root и подключает общие ассеты;
- shell.js реализует B1 (меню/подменю, темы, язык, пилюля research/demo,
  UTC + сессия) и B9 (свежесть ok/stale, источник, замещено/без источника,
  время сервера);
- /api/health отдаёт счётчики fidelity из кэша тезиса (аддитивно).
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
WEB = ROOT / "web"

SEAT_COLORS = {
    "CHIEF": "#b48cf0",
    "SCOUT": "#35d6e8",
    "SIGNAL": "#f0a35e",
    "SNIPER": "#f07a7a",
    "RISK": "#4ade80",
    "EXIT": "#a78bfa",
    "WHALE": "#e8d05e",
    "RUG": "#7aa2f7",
    "VERIFY": "#5eead4",
    "JOURNAL": "#93c5fd",
}

ACTIVE_PAGES = ("desk_v2.html", "screen.html", "chart.html", "reviews.html", "faq.html",
                "zones_map.html", "reversals.html", "breakouts.html", "pipeline.html",
                "llm_review.html", "oracle.html", "paper.html", "heat.html",
                "validation.html", "replay.html", "verdicts.html", "calibration.html",
                "plans.html", "closed.html", "export.html", "capital.html", "alerts.html")


def read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def test_tokens_css_is_single_source():
    css = read("tokens.css")
    low = css.lower()
    assert css.count(":root") == 1
    for hexv in ("#070b0d", "#0e161a", "#132026", "#1d3038", "#4cc9f0",
                 "#ffb703", "#3ddc84", "#ff3b30", "#e8f1f2", "#9fb3b8", "#6b8087"):
        assert hexv in low, f"нет oxide-цвета {hexv}"
    assert '[data-theme="fable"]' in css
    for seat, hexv in SEAT_COLORS.items():
        assert f"--seat-{seat.lower()}: {hexv}" in low, f"нет цвета места {seat}"
    for radius in ("--radius-16: 16px", "--radius-12: 12px", "--radius-10: 10px"):
        assert radius in css
    for space in ("--space-4: 4px", "--space-8: 8px", "--space-12: 12px", "--space-14: 14px"):
        assert space in css
    for fs in ("--fs-num-12: 12px", "--fs-num-14: 14px", "--fs-num-16: 16px",
               "--fs-num-24: 24px", "--fs-num-32: 32px"):
        assert fs in css
    assert "ui-monospace" in css


def test_components_css_has_required_blocks_without_root():
    css = read("components.css")
    assert ":root" not in css
    for cls in (".panel", ".card", ".kv", ".stat", ".tag", ".badge", ".seat",
                ".tblwrap", ".toast", ".tabbar", ".dropdown", ".spark", ".zone",
                ".marker", ".ld-shellbar", ".ld-statusbar", ".ld-pill", ".ld-crumbs"):
        assert cls in css, f"components.css без {cls}"
    for seat in SEAT_COLORS:
        assert f'.seat[data-seat="{seat}"]' in css, f"нет стиля места {seat}"
    assert "max-width: 768px" in css
    assert "prefers-reduced-motion" in css


def test_no_page_declares_root_and_all_link_shared_css():
    pages = sorted(list(WEB.glob("*.html")) + list((WEB / "legacy").glob("*.html")))
    assert len(pages) >= 10
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert ":root" not in html, f"{page.relative_to(WEB)} объявляет :root"
        assert 'href="/tokens.css"' in html, f"{page.relative_to(WEB)} без tokens.css"
        assert 'href="/components.css"' in html, f"{page.relative_to(WEB)} без components.css"
    roots = {p.name: p.read_text(encoding="utf-8").count(":root")
             for p in sorted(WEB.glob("*.css"))}
    assert roots == {"components.css": 0, "tokens.css": 1, "redesign.css": 0}


def test_active_pages_include_shell_stack():
    for name in ACTIVE_PAGES:
        html = read(name)
        assets = ["/tokens.css", "/components.css", "/i18n.js", "/mode.js", "/shell.js"]
        if name != "screen.html":
            assets.append("/strip.js")
        for asset in assets:
            assert asset in html, f"{name} не подключает {asset}"


def test_mobile_polish_rules():
    css = read("components.css")
    for needle in ("@media (max-width: 640px)", "overflow-x: clip",
                   "scroll-snap-type: x mandatory", ".ld-strip-chip { flex: none; }",
                   ".ld-statusbar .ld-status-item:nth-child(2)",
                   ".ld-crumbs { display: none; }"):
        assert needle in css, f"components.css без мобильного правила {needle}"
    # Screener hides low-priority columns on phones instead of forcing a
    # 980px-wide table into a 390px viewport.
    screen = read("screen.html")
    assert "thead th:nth-child(4),tbody td:nth-child(4)" in screen
    assert "table{min-width:0}" in screen


def test_active_pages_mount_shared_strip():
    for name in ACTIVE_PAGES:
        html = read(name)
        if name == "screen.html":
            assert 'id="strip"' in html
        else:
            assert "data-ld-strip" in html, f"{name} не монтирует общую ленту B2"
    css = read("components.css")
    for cls in (".ld-strip-head", ".ld-icard", ".ld-strip-chip", ".ld-sig"):
        assert cls in css, f"components.css без {cls}"


def test_asset_routes_serve_f11_files():
    import liquidity_desk.webui as webui

    for fn, filename, media in (
        (webui.tokens_css, "tokens.css", "text/css"),
        (webui.components_css, "components.css", "text/css"),
        (webui.shell_js, "shell.js", "application/javascript"),
        (webui.strip_js, "strip.js", "application/javascript"),
    ):
        resp = fn()
        assert resp.status_code == 200
        assert resp.media_type == media
        assert resp.body.decode("utf-8") == read(filename)
        assert resp.headers["cache-control"] == "no-store"


def test_shell_b1_menu_themes_language_clock():
    js = read("shell.js")
    for needle in ('id="ldMenu"', 'id="ldMenuPanel"', 'ld-menu-btn', 'ld-menu-group-btn',
                   'ld-submenu', 'ld-nav-disabled', 'aria-expanded', 'aria-controls',
                   'aria-current="page"', 'role="navigation"', "ld-crumbs",
                   'id="ldDeskPill"', 'shell.pill', 'id="ldClock"', "shell.clock",
                   "session.london", "session.london_ny", "session.newyork",
                   "session.late", "session.asia", 'id="ldThemeBtn"',
                   'THEME_KEY = "ld_theme"', 'THEMES = ["oxide", "fable"]',
                   "setTheme", "shell.theme.oxide", "shell.theme.fable",
                   '"Escape"', '"ArrowDown"', '"ArrowUp"', "stopPropagation",
                   "window.LD_I18N", "ld:lang"):
        assert needle in js, f"shell.js: нет {needle}"
    for section_key in ("shell.nav.overview", "shell.nav.market", "shell.nav.zones",
                        "shell.nav.agents", "shell.nav.validation", "shell.nav.journal",
                        "shell.nav.system"):
        assert section_key in js, f"shell.js: нет секции {section_key}"
    for href in ('"/"', '"/screen"', '"/chart"', '"/reviews"', '"/faq"'):
        assert href in js, f"shell.js: нет ссылки {href}"


def test_shell_b9_status_bar_fields():
    js = read("shell.js")
    for needle in ('"ldStatusBar"', "ld-statusbar", "ld-status-dot",
                   "/api/health", "/api/healthz", "STALE_AFTER_S = 90 * 60",
                   "thesis_cache_age_s", "substituted_count", "no_source_count",
                   "shell.status.", "shell.status.source",
                   "shell.status.subst", "shell.status.nosrc", "shell.status.server",
                   "serverClock", "shell.status.ageMin"):
        assert needle in js, f"shell.js: нет B9-элемента {needle}"
    # Ошибка health не выдумывает числа: подставляется «—»/нет данных.
    assert '"—"' in js
    assert "health недоступен" not in js  # текст берётся из i18n, не хардкодом


def test_shell_pill_forbids_auto_modes():
    js = read("shell.js").lower()
    for word in ("auto", "trading", "live"):
        assert word not in js, f"shell.js содержит запрещённое слово {word!r}"
    i18n = read("i18n.js")
    pills = re.findall(r'"shell\.pill":\s*"([^"]+)"', i18n)
    assert len(pills) == 2, "shell.pill должен быть в ru и en"
    for text in pills:
        assert "research/demo" in text
        for bad in ("auto", "trading", "live"):
            assert bad not in text.lower()


def test_shell_keys_translated_in_both_languages():
    i18n = read("i18n.js")
    used = set(re.findall(r'"(shell\.[A-Za-z0-9_.]+|session\.[a-z_]+)"', read("shell.js")))
    used = {k.rstrip(".") for k in used if not k.endswith(".") or k == "shell.status."}
    used.discard("shell.status")
    used.update({"shell.status.ok", "shell.status.stale"})
    assert len(used) >= 45
    missing = sorted(k for k in used if i18n.count(f'"{k}"') < 2)
    assert not missing, f"нет перевода ru/en для: {missing}"
    assert '"shell.clock": "UTC {hm} · {session}"' in i18n


def test_shell_two_level_menu_and_lang_toggle():
    """B1: 1-level dropdown with 2-level submenus; shared RU/EN toggle."""
    js = read("shell.js")
    groups = re.findall(r'key: "shell\.nav\.[A-Za-z0-9]+", items: \[', js)
    assert len(groups) >= 6, f"ожидалось >=6 групп подменю, найдено {len(groups)}"
    assert '{ key: "shell.nav.overview", href: "/" }' in js
    # Каждая группа обязана иметь хотя бы один пункт второго уровня.
    for m in re.finditer(r'key: "shell\.nav\.[A-Za-z0-9]+", items: \[(.*?)\]', js, re.S):
        assert '"shell.nav.' in m.group(1), "пустое подменю в NAV"
    i18n = read("i18n.js")
    for needle in ('id = "ldLangToggle"', 'data-lang="ru"', 'data-lang="en"',
                   'KEY = "ld_lang"', "setLang: setLang", "get lang()",
                   '"lang.aria"', 'new CustomEvent("ld:lang"'):
        assert needle in i18n, f"i18n.js: нет {needle}"


def test_b2_b3_labels_escaped_and_i18n():
    """B2 Δ24Ч label comes from i18n; B3 popover/list escape event text."""
    strip = read("strip.js")
    assert 't("screen.th.chg")' in strip
    assert 'esc(t("strip.empty"))' in strip
    assert 'esc(sym)' in strip
    screen = read("screen.html")
    assert 'T("screen.th.chg")' in screen
    for call in ('esc(sym)', 'esc(T("screen.th.chg"))', 'badgeHtml(sym)'):
        assert call in screen, f"screen.html: нет {call}"
    chart = read("chart.html")
    for call in ("cleanEventText", "esc(meta.text", "esc(it.text)",
                 "esc(T(\"chart.events.empty\"))"):
        assert call in chart, f"chart.html: нет {call}"
    i18n = read("i18n.js")
    assert i18n.count('"screen.th.chg"') == 2
    assert i18n.count('"strip.empty"') == 2
    assert i18n.count('"chart.events.empty"') == 2


def test_health_fidelity_counts_helper():
    import liquidity_desk.webui as webui

    raw = {"data": {"fidelity": {"XAUUSD": "proxy", "GBPJPY": "none",
                                 "EURUSD": "exact", "DAX": "none"}}}
    assert webui._thesis_cache_fidelity(raw) == (1, 2)
    assert webui._thesis_cache_fidelity({}) == (None, None)
    assert webui._thesis_cache_fidelity({"data": {}}) == (None, None)
    assert webui._thesis_cache_fidelity(None) == (None, None)
    assert webui._thesis_cache_fidelity(["broken"]) == (None, None)
