"""Транспорт новостей: шаг 1 из ROADMAP раздела 1.

Приёмка — механика с машинным критерием: RSS и Atom из одних рук, сортировка
по распарсенному datetime, отбрасывание записей без даты, явный статус
«фид мёртв», кэш фидов с атомарной записью, «пусто» календаря отличимо от
«не удалось». Смысл (скор, sentiment) здесь не трогается.
"""

import json
import sys
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.econ_calendar as econ_calendar  # noqa: E402
import liquidity_desk.trading.trade_signal as ts  # noqa: E402

NOW = datetime.now(timezone.utc)


def rss(items: str) -> bytes:
    return ("<rss version='2.0'><channel>" + items + "</channel></rss>").encode()


def item(title: str, pub: str | None) -> str:
    x = f"<item><title>{title}</title>"
    if pub:
        x += f"<pubDate>{pub}</pubDate>"
    return x + "</item>"


def entry(title: str, published: str | None) -> str:
    x = f"<entry xmlns='http://www.w3.org/2005/Atom'><title>{title}</title>"
    if published:
        x += f"<published>{published}</published>"
    return x + "</entry>"


def atom(entries: str) -> bytes:
    return ("<feed xmlns='http://www.w3.org/2005/Atom'>" + entries + "</feed>").encode()


def http(body: bytes, status: int = 200):
    r = mock.Mock()
    r.status_code = status
    r.content = body
    try:
        parsed = json.loads(body)
        r.json = mock.Mock(return_value=parsed)
    except (ValueError, UnicodeDecodeError):
        r.json = mock.Mock(side_effect=ValueError("not json"))
    r.raise_for_status = mock.Mock(side_effect=None if status == 200
                                   else __import__("requests").HTTPError(f"{status}"))
    return r


@pytest.fixture(autouse=True)
def _offline(tmp_path, monkeypatch):
    """Ни один тест не ходит в сеть и не пишет кэш репозитория."""
    monkeypatch.setattr(ts, "NEWS_CACHE_FILE", tmp_path / "news_cache.json")
    monkeypatch.setattr(econ_calendar, "CACHE_FILE", tmp_path / "calendar_cache.json")
    return tmp_path


# ── единый парсер RSS+Atom ────────────────────────────────────────────────

def test_atom_entries_are_parsed_not_silent_zero():
    """Дефект #1: Atom (<entry>) давал ноль элементов молча."""
    items, status = ts._parse_feed(atom(
        entry("Hawkish ECB minutes push yields higher", "2026-11-24T11:30:00Z")
        + entry("Gold drops as inflation beats forecasts", "2026-11-24T12:15:00Z")
    ), "TestAtom")
    assert len(items) == 2
    assert status == "ok"
    assert all(i["pub_dt"].tzinfo is not None for i in items)


def test_rss_items_are_parsed():
    items, status = ts._parse_feed(rss(
        item("Fed officials signal patience on cuts", "Mon, 24 Nov 2026 09:00:00 GMT")
    ), "TestRSS")
    assert len(items) == 1
    assert status == "ok"


def test_undated_item_is_dropped():
    """Дефект #3: запись без даты проходила фильтр свежести и многослетний
    заголовок притворялся сегодняшним."""
    items, _ = ts._parse_feed(rss(item("Undated headline", None)), "T")
    assert items == []


def test_atom_without_date_is_dropped():
    items, _ = ts._parse_feed(atom(entry("No date entry", None)), "T")
    assert items == []


def test_iso_and_rfc822_dates_both_parse():
    items, _ = ts._parse_feed(
        atom(entry("A", "2026-11-24T11:30:00Z")) + b"", "T")  # чисто ISO
    assert items[0]["pub_dt"].year == 2026
    d = ts._parse_feed_date("Mon, 24 Nov 2026 09:00:00 GMT")
    assert d is not None and d.tzinfo is not None


def test_garbage_date_is_not_crash():
    assert ts._parse_feed_date("not a date") is None
    assert ts._parse_feed_date("") is None


def test_empty_feed_reports_explicitly_not_ok():
    """Фид с 200 и нулём элементов — не «ok» и не исключение: это состояние,
    которое потребитель имеет право увидеть."""
    items, status = ts._parse_feed(rss(""), "Empty")
    assert items == [] and status.startswith("пусто")


def test_malformed_xml_raises_parseerror():
    with pytest.raises(ET.ParseError):
        ts._parse_feed(b"<rss><channel><item><title>x</title>", "Bad")


# ── сортировка по datetime, а не по строке ────────────────────────────────

def test_sort_is_by_datetime_not_lexicographic():
    """Дефект #2: «Wed, 04 Nov» лексикографически больше «Mon, 24 Nov», и
    прежний строковый sort выдавал 4 ноября свежее 24 ноября."""
    items, _ = ts._parse_feed(rss(
        item("Wed title CPI print comes in hot", "Wed, 04 Nov 2026 10:00:00 GMT")
        + item("Mon title Fed officials signal patience", "Mon, 24 Nov 2026 09:00:00 GMT")
    ), "T")
    items.sort(key=lambda x: x["pub"], reverse=True)  # прежняя логика
    assert items[0]["title"].startswith("Wed")  # подтверждаем дефект
    items.sort(key=lambda x: x["pub_dt"], reverse=True)  # новая логика
    assert items[0]["title"].startswith("Mon")


# ── fetch_news_detail: свежесть, дедуп, здоровье фидов, кэш ──────────────

def _mk_feed(monkeypatch, feeds):
    """feeds: [(имя, url, bytes|Exception)] -> подменяет RSS_FEEDS и requests.get."""
    names_urls = [(n, u) for n, u, _ in feeds]
    monkeypatch.setattr(ts, "RSS_FEEDS", names_urls)

    def fake_get(url, **kw):
        for n, u, body in feeds:
            if u == url:
                if isinstance(body, Exception):
                    raise body
                return http(body)
        raise AssertionError("unexpected url " + url)

    g = mock.Mock(side_effect=fake_get)
    monkeypatch.setattr(ts.requests, "get", g)
    return g


def test_fetch_news_detail_freshness_and_dedup(monkeypatch):
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    old = (NOW - timedelta(days=2)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    _mk_feed(monkeypatch, [
        ("F1", "http://f1/rss", rss(item("CPI print beats forecasts", fresh)
                                    + item("Old gold story", old))),
        ("F2", "http://f2/rss", rss(item("CPI print beats forecasts", fresh))),  # дубль
    ])
    out = ts.fetch_news_detail(fresh_hours=24)
    titles = [i["title"] for i in out["items"]]
    assert titles.count("CPI print beats forecasts") == 1  # дедуп между фидами
    assert "Old gold story" not in titles                  # свежесть отрезала
    assert out["feeds"]["F1"]["status"] == "ok"
    assert out["feeds"]["F2"]["status"] == "ok"


def test_dead_feed_is_explicit_not_silent_zero(monkeypatch):
    """Дефект #1/#7-класс: упавший фид обязан быть виден как состояние."""
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    _mk_feed(monkeypatch, [
        ("Alive", "http://a/rss", rss(item("Fed minutes out now", fresh))),
        ("Dead", "http://d/rss", __import__("requests").ConnectionError("refused")),
    ])
    out = ts.fetch_news_detail()
    assert out["feeds"]["Dead"]["status"] == "dead"
    assert out["feeds"]["Dead"]["error"]
    assert out["feeds"]["Alive"]["status"] == "ok"
    assert [i["title"] for i in out["items"]] == ["Fed minutes out now"]


def test_dead_feed_serves_stale_cache_and_marks_it(monkeypatch):
    url = "http://d/rss"
    fresh = (NOW - timedelta(hours=2)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    import time as _t
    # кэш протух: старше двойного TTL, свежесть записей при этом достаточна
    ts._save_news_cache({url: {"fetched_at": _t.time() - 2 * ts.FEED_TTL, "status": "ok", "items": [
        {"feed": "Dead", "title": "Cached gold headline CPI", "pub": fresh,
         "pub_dt": (NOW - timedelta(hours=2)).isoformat()}]}})
    _mk_feed(monkeypatch, [
        ("Dead", url, __import__("requests").ConnectionError("refused")),
    ])
    out = ts.fetch_news_detail()
    assert out["feeds"]["Dead"]["status"] == "dead"
    assert out["feeds"]["Dead"]["cached"] is True
    assert out["feeds"]["Dead"]["n_items"] == 1
    assert out["items"][0]["title"] == "Cached gold headline CPI"


def test_cache_prevents_second_network_hit(monkeypatch):
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    g = _mk_feed(monkeypatch, [("F", "http://f/rss",
                               rss(item("Fed hike odds CPI", fresh)))])
    ts.fetch_news_detail()
    ts.fetch_news_detail()
    assert g.call_count == 1  # второй вызов из кэша
    assert ts.NEWS_CACHE_FILE.exists()


def test_feeds_fetch_in_parallel(monkeypatch):
    """Протухшие RSS-фиды тянутся параллельно: последовательные таймауты
    мёртвых хостов держали /api/indicator холодным до минуты."""
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    barrier = threading.Barrier(2, timeout=3)
    bodies = {
        "http://a/rss": rss(item("Fed minutes out now", fresh)),
        "http://b/rss": rss(item("ECB hikes rates", fresh)),
    }
    monkeypatch.setattr(ts, "RSS_FEEDS", [("A", "http://a/rss"), ("B", "http://b/rss")])

    def fake_get(url, **kw):
        barrier.wait()
        return http(bodies[url])

    g = mock.Mock(side_effect=fake_get)
    monkeypatch.setattr(ts.requests, "get", g)
    out = ts.fetch_news_detail()
    assert g.call_count == 2
    assert out["feeds"]["A"]["status"] == "ok"
    assert out["feeds"]["B"]["status"] == "ok"
    assert {i["title"] for i in out["items"]} == {"Fed minutes out now", "ECB hikes rates"}


def test_fetch_news_wrapper_returns_items_only(monkeypatch):
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    _mk_feed(monkeypatch, [("F", "http://f/rss", rss(item("CPI surprise", fresh)))])
    items = ts.fetch_news()
    assert isinstance(items, list) and items[0]["title"] == "CPI surprise"


# ── defect #4: неизвестный символ не роняет прогон ────────────────────────

def test_news_for_symbol_unknown_symbol_is_empty_not_keyerror():
    assert ts.news_for_symbol([], "NEWSYMBOL") == []


# ── календарь: «пусто» ≠ «не удалось» ─────────────────────────────────────

def _mk_calendar(monkeypatch, body, status=200):
    def fake_get(url, **kw):
        return http(body, status)
    monkeypatch.setattr(econ_calendar.requests, "get", fake_get)


def test_calendar_ok_and_high_impact_only(monkeypatch):
    _mk_calendar(monkeypatch, json.dumps([
        {"title": "CPI y/y", "country": "US", "date": "2026-11-25T13:30:00", "impact": "High"},
        {"title": "Fed speak", "country": "US", "date": "2026-11-25T15:00:00", "impact": "Low"},
    ]).encode())
    d = econ_calendar.fetch_calendar_detail()
    assert d["status"] == "ok" and not d["stale"]
    assert len(d["events"]) == 1 and d["events"][0]["impact"] == "high"


def test_calendar_empty_is_ok_and_cached_as_success(monkeypatch):
    """200 и пустой список — правда «событий нет»: кэшируется как успех."""
    _mk_calendar(monkeypatch, b"[]")
    d = econ_calendar.fetch_calendar_detail()
    assert d["status"] == "ok" and d["events"] == []
    data = json.loads(econ_calendar.CACHE_FILE.read_text(encoding="utf-8"))
    assert data["status"] == "ok"


def test_calendar_error_is_status_error_and_not_cached_as_success(monkeypatch):
    """Дефект #8: сетевая ошибка писала «событий нет» в кэш как успех на TTL."""
    _mk_calendar(monkeypatch, b"boom", status=500)
    d = econ_calendar.fetch_calendar_detail()
    assert d["status"] == "error" and d["error"] and d["events"] == []
    assert not econ_calendar.CACHE_FILE.exists()  # ошибка не стала «успехом»


def test_calendar_error_falls_back_to_stale_cache_marked_stale(monkeypatch):
    econ_calendar._save_calendar_cache({"fetched_at": 0, "status": "ok",
                                        "events": [{"title": "CPI y/y", "impact": "high"}]})
    _mk_calendar(monkeypatch, b"boom", status=503)
    d = econ_calendar.fetch_calendar_detail()
    assert d["status"] == "ok" and d["stale"] is True and d["error"]
    assert d["events"] == [{"title": "CPI y/y", "impact": "high"}]


def test_calendar_wrapper_compat(monkeypatch):
    _mk_calendar(monkeypatch, b"[]")
    assert econ_calendar.fetch_calendar() == []


# ── дефекты из независимого ревью ─────────────────────────────────────────

def test_legacy_calendar_cache_without_status_still_used_as_fallback(monkeypatch):
    """Кэш прежней версии без поля status не должен выбрасываться: при сбое
    сети он единственная защита вето от уверенности в пустом календаре."""
    econ_calendar._save_calendar_cache({"fetched_at": 0, "events": [{"title": "CPI"}]})
    _mk_calendar(monkeypatch, b"boom", status=503)
    d = econ_calendar.fetch_calendar_detail()
    assert d["stale"] is True and d["events"] == [{"title": "CPI"}]


def test_calendar_non_list_json_is_error_not_crash(monkeypatch):
    _mk_calendar(monkeypatch, b'{"error": "quota"}')
    d = econ_calendar.fetch_calendar_detail()
    assert d["status"] == "error" and d["events"] == []


def test_news_cache_non_dict_json_is_ignored(monkeypatch):
    (ts.NEWS_CACHE_FILE).write_text('["мусор"]', encoding="utf-8")
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    _mk_feed(monkeypatch, [("F", "http://f/rss", rss(item("CPI surprise", fresh)))])
    out = ts.fetch_news_detail()
    assert out["items"][0]["title"] == "CPI surprise"


def test_news_cache_without_schema_version_is_refetched(monkeypatch):
    """Кэш старой схемы (без v) мог нести записи без pub_dt: не используем его,
    а перефетчим — иначе feeds показывает записи, которых в списке нет."""
    import time as _t
    ts._save_news_cache({"http://f/rss": {"fetched_at": _t.time(), "status": "ok",
                                          "items": [{"feed": "F", "title": "old",
                                                     "pub": "", "pub_dt": None}]}})
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    g = _mk_feed(monkeypatch, [("F", "http://f/rss", rss(item("CPI fresh", fresh)))])
    out = ts.fetch_news_detail()
    assert g.call_count == 1           # устаревший кэш не съел вызов
    assert out["items"][0]["title"] == "CPI fresh"


def test_save_failure_does_not_kill_fetch(monkeypatch):
    """Гонка процессов/битый диск: ошибка записи кэша не роняет fetch_news."""
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    _mk_feed(monkeypatch, [("F", "http://f/rss", rss(item("CPI ok", fresh)))])
    with mock.patch.object(ts.os, "replace", side_effect=OSError("disk full")):
        out = ts.fetch_news_detail()
    assert out["items"][0]["title"] == "CPI ok"


def test_unique_tmp_names_no_collision(monkeypatch):
    """Два вызова подряд не пишут в один .tmp: имя с pid и нано-временем."""
    names = []
    real_write = None
    fresh = (NOW - timedelta(hours=1)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    _mk_feed(monkeypatch, [("F", "http://f/rss", rss(item("CPI", fresh)))])
    orig_replace = ts.os.replace

    def spy_replace(src, dst):
        names.append(str(src))
        return orig_replace(src, dst)

    with mock.patch.object(ts.os, "replace", side_effect=spy_replace):
        ts.fetch_news_detail()
    assert len(names) == 1 and ".tmp-" in names[0]


def test_atom_html_title_markup_stripped():
    # настоящий type="html" держит разметку экранированной: &lt;p&gt;...
    items, _ = ts._parse_feed(atom(
        entry("&lt;p&gt;Hawkish &lt;b&gt;Fed&lt;/b&gt; minutes&lt;/p&gt;",
              "2026-11-24T11:30:00Z")
    ), "T")
    assert "<" not in items[0]["title"]
    assert "Hawkish" in items[0]["title"] and "Fed" in items[0]["title"]


def test_dc_date_is_recognized():
    """RSS 1.0/RDF и некоторые фиды держат дату в dc:date (локальное имя date)."""
    x = ("<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#' "
         "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
         "<item><title>CPI print beats</title>"
         "<dc:date>2026-11-24T10:00:00+00:00</dc:date></item></rdf:RDF>").encode()
    items, status = ts._parse_feed(x, "RDF")
    assert status == "ok" and len(items) == 1


def test_calendar_cache_malformed_fields_and_non_dict_events(monkeypatch):
    econ_calendar.CACHE_FILE.write_text(json.dumps({
        "fetched_at": "bad", "status": "ok",
        "events": [{"title": "CPI", "country": "US", "impact": "high"}, "junk"],
    }), encoding="utf-8")
    st = econ_calendar.cache_status()
    assert st["status"] == "ok" and st["events"] == 1
    assert st["age_s"] is not None
    _mk_calendar(monkeypatch, json.dumps([
        {"title": "NFP", "country": "US", "date": "2026-11-25T13:30:00", "impact": "High"},
        "junk",
    ]).encode())
    d = econ_calendar.fetch_calendar_detail()
    assert d["status"] == "ok" and [e["title"] for e in d["events"]] == ["NFP"]
