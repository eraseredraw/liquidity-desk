"""F14: additive /api/agents + /api/desk/events and B5/B6в/B8 contracts."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.webui as webui  # noqa: E402

WEB = ROOT / "web"
SEATS = ["CHIEF", "SCOUT", "SIGNAL", "SNIPER", "RISK",
         "EXIT", "WHALE", "RUG", "VERIFY", "JOURNAL"]


def _write_events(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def test_agents_api_roster_only_from_recorded_events(tmp_path, monkeypatch):
    path = tmp_path / "agent_events.jsonl"
    _write_events(path, [
        {"ts": "2026-12-19T10:00:00+00:00", "seat": "CHIEF",
         "kind": "validation_f9", "text": "first"},
        {"ts": "2026-12-19T11:00:00+00:00", "seat": "SNIPER",
         "kind": "chain_candidate", "text": "second"},
        {"ts": "2026-12-19T12:00:00+00:00", "seat": "CHIEF",
         "kind": "llm_review", "text": "third"},
        {"ts": "2026-12-19T13:00:00+00:00", "seat": "NOBODY",
         "kind": "unknown", "text": "ignored for roster"},
    ])
    monkeypatch.setenv("LD_AGENT_EVENTS", str(path))

    data = webui.agents_api()
    assert data["ok"] is True
    assert data["mode"] == "research/demo"
    assert data["read_only"] is True
    assert data["orders_sent"] is False
    assert data["count"] == 10 and len(data["seats"]) == 10
    assert [s["seat"] for s in data["seats"]] == SEATS
    assert data["events_total"] == 4
    assert data["seats_with_events"] == 2

    by_seat = {s["seat"]: s for s in data["seats"]}
    assert by_seat["CHIEF"]["events_count"] == 2
    assert by_seat["CHIEF"]["state"] == "events_recorded"
    # load_events returns newest first; last_event is the latest recorded event.
    assert by_seat["CHIEF"]["last_event"] == {
        "ts": "2026-12-19T12:00:00+00:00", "kind": "llm_review", "text": "third",
    }
    assert by_seat["SNIPER"]["events_count"] == 1
    assert by_seat["SNIPER"]["last_event"]["kind"] == "chain_candidate"
    for seat in SEATS:
        if seat in ("CHIEF", "SNIPER"):
            continue
        row = by_seat[seat]
        assert row["events_count"] == 0, seat
        assert row["state"] == "no_events", seat
        assert row["last_event"] is None, seat
    assert "NOBODY" not in by_seat


def test_agents_api_missing_file_has_no_invented_activity(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "missing.jsonl"))
    data = webui.agents_api()
    assert data["count"] == 10
    assert data["events_total"] == 0
    assert data["seats_with_events"] == 0
    for row in data["seats"]:
        assert row["events_count"] == 0
        assert row["state"] == "no_events"
        assert row["last_event"] is None


def test_desk_events_api_limit_order_and_kind_filter(tmp_path, monkeypatch):
    path = tmp_path / "agent_events.jsonl"
    _write_events(path, [
        {"ts": "2026-12-19T10:00:00+00:00", "seat": "CHIEF", "kind": "a", "text": "1"},
        {"ts": "2026-12-19T11:00:00+00:00", "seat": "SNIPER", "kind": "chain_candidate", "text": "2"},
        {"ts": "2026-12-19T12:00:00+00:00", "seat": "CHIEF", "kind": "b", "text": "3"},
    ])
    monkeypatch.setenv("LD_AGENT_EVENTS", str(path))

    data = webui.desk_events(limit=2)
    assert data["source"] == "agent_events.jsonl"
    assert data["count"] == 2
    assert [e["text"] for e in data["events"]] == ["3", "2"]

    only = webui.desk_events(kind="chain_candidate")
    assert only["count"] == 1
    assert only["events"][0]["seat"] == "SNIPER"


def test_f14_routes_and_ui_contract():
    paths = {r.path for r in webui.app.routes}
    assert "/api/agents" in paths
    assert "/api/desk/events" in paths

    html = (WEB / "desk_v2.html").read_text(encoding="utf-8")
    for needle in ('data-tab="desk"', 'id="tabDesk"', 'id="agentsList"',
                   'id="eventsList"', 'id="eventsRefresh"', "/api/agents",
                   "/api/desk/events", "data-seat", "LD_SHELL.toast",
                   "esc(T(\"v2.agents.error\"", "esc(T(\"v2.events.empty\"))"):
        assert needle in html, f"desk_v2.html: нет {needle}"

    js = (WEB / "shell.js").read_text(encoding="utf-8")
    for needle in ('"ldToasts"', "function toast(", "role", "toast: toast"):
        assert needle in js, f"shell.js: нет {needle}"

    css = (WEB / "components.css").read_text(encoding="utf-8")
    for cls in (".ld-toasts", ".seats-grid", ".seat-card", ".evstream", ".evitem"):
        assert cls in css, f"components.css: нет {cls}"
    i18n = (WEB / "i18n.js").read_text(encoding="utf-8")
    for key in ("v2.tab.desk", "v2.agents.title", "v2.agents.summary",
                "v2.agents.noEvents", "v2.events.title", "v2.events.empty",
                "v2.events.error", "v2.toast.newEvents"):
        assert i18n.count(f'"{key}"') == 2, f"i18n.js: {key} должен быть в ru и en"
