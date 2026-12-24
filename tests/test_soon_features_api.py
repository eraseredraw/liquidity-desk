"""Seven «скоро» menu features: read-only API contracts and UI wiring.

No network calls, no invented market data, no signal generation.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.analysis_context as ac  # noqa: E402
import liquidity_desk.llm.oracle as oracle  # noqa: E402
import liquidity_desk.trading.sentinel as sentinel  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


def _write_events(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def _write_lines(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fake_context():
    return ac.AnalysisContext.build(
        thesis={
            "generated": "2026-12-23T18:00:00+00:00",
            "source": "test",
            "symbols": {
                "XAUUSD": {
                    "ok": True,
                    "levels": {"price": 3600.0, "atr_h1": 10.0, "zone_below": 3590.0,
                               "zone_above": 3620.0, "support": 3595.0, "resistance": 3630.0,
                               "mtf": {"h1": [3595.0, 3630.0]}, "fib": {"0.5": 3605.0}},
                    "direction": {"direction": "short", "conviction": 3,
                                  "trends": {"trend_h1": "bearish"}},
                    "dist_atr": 0.5, "tier": "C", "tier_text": "наблюдение",
                    "blocking": ["вне kill-zone"], "tradable": False,
                    "gate_mode": "observe", "price_fidelity": "exact",
                },
                "SKIPME": {"ok": False},
            },
        },
        snapshot={"symbols": {}},
    )


def test_zones_map_reads_only_existing_thesis(monkeypatch):
    ctx = _fake_context()
    monkeypatch.setattr(ac, "request_context", lambda force=False: ctx)
    d = webui.zones_map_data()
    assert d["status"] == "ok"
    assert d["count"] == 1
    row = d["symbols"]["XAUUSD"]
    assert row["price"] == 3600.0
    assert row["zone_below"] == 3590.0
    assert row["mtf"] == {"h1": [3595.0, 3630.0]}
    assert row["fib"] == {"0.5": 3605.0}
    assert row["blocking"] == ["вне kill-zone"]
    assert "SKIPME" not in d["symbols"]
    assert "не ордера" in d["note"]


def test_setups_api_exposes_train_test_blocks():
    d = webui.setups_api()
    assert d["status"] == "ok"
    block = d["symbols"]["XAUUSD"]["breakout_h1"]
    for key in ("split_70_30", "walk_forward", "bootstrap", "p_value",
                "buy_and_hold", "zone_count"):
        assert key in block, key
    assert "train" in block["split_70_30"] and "test" in block["split_70_30"]
    assert "windows" in block["walk_forward"]
    assert d["multiple_testing"]["holm"]["k_tests"] > 0
    assert d["costs"]["measured"] is False


def test_pipeline_data_reads_trace_and_seats(tmp_path, monkeypatch):
    state = tmp_path / "sentinel_state.json"
    state.write_text(json.dumps({
        "XAUUSD": {
            "last_check": "2026-12-23T18:00:00+00:00",
            "loop": {"strategies_run": ["zone"], "num_signals": 0,
                     "stop_reason": "no_signals"},
            "trace": [{"step": 0, "sid": None, "ok": True, "detail": "routing"}],
            "evaluations": ["XAUUSD: no signals"],
        },
    }), encoding="utf-8")
    monkeypatch.setattr(sentinel, "STATE", state)
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "events.jsonl"))
    d = webui.pipeline_data()
    assert d["status"] == "ok"
    assert d["symbols"]["XAUUSD"]["trace"][0]["detail"] == "routing"
    assert d["symbols"]["XAUUSD"]["evaluations"] == ["XAUUSD: no signals"]
    assert d["agents"]["count"] == 10
    assert d["agents"]["orders_sent"] is False


def test_sentinel_run_cycle_persists_e3_trace(tmp_path, monkeypatch):
    import liquidity_desk.trading.sentinel as s

    state = tmp_path / "sentinel_state.json"
    monkeypatch.setattr(s, "STATE", state)
    monkeypatch.setattr(s, "CONFIG", tmp_path / "sentinel_config.json")
    monkeypatch.setattr(s, "LOG", tmp_path / "sentinel.log")
    monkeypatch.setattr(s, "load_config", lambda: {"symbols": ["XAUUSD"]})
    monkeypatch.setattr(ac, "request_context", lambda force=False: _fake_context())
    monkeypatch.setattr(s, "load_state", lambda: {})
    monkeypatch.setattr(s, "run_loop", lambda *a, **kw: {
        "strategies_run": ["zone"], "signals": {},
        "stop_reason": "no_signals",
        "trace": [{"step": 0, "sid": None, "ok": True, "detail": "routing"}],
        "evaluations": ["XAUUSD: no signals"],
        "llm_reviews": [],
    })
    monkeypatch.setattr(s, "in_kill_zone", lambda *a, **kw: False)
    import liquidity_desk.llm.assistant_forecast as assistant_forecast
    monkeypatch.setattr(assistant_forecast, "record_for_context", lambda *a, **kw: None)
    s.check(s.load_config())
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["XAUUSD"]["trace"][0]["detail"] == "routing"
    assert saved["XAUUSD"]["evaluations"] == ["XAUUSD: no signals"]


def test_llm_reviews_data_distinguishes_reviews_and_skips(tmp_path, monkeypatch):
    path = tmp_path / "agent_events.jsonl"
    _write_events(path, [
        {"ts": "2026-12-23T10:00:00+00:00", "seat": "CHIEF",
         "kind": "llm_review", "text": "ok",
         "artifact": {"bull": "b", "bear": "s", "judge": "1) AGREED"}},
        {"ts": "2026-12-23T11:00:00+00:00", "seat": "CHIEF",
         "kind": "llm_review_skipped", "text": "skipped", "reason": "no_llm_router"},
        {"ts": "2026-12-23T12:00:00+00:00", "seat": "SNIPER",
         "kind": "chain_candidate", "text": "ignored"},
    ])
    monkeypatch.setenv("LD_AGENT_EVENTS", str(path))
    d = webui.llm_reviews_data()
    assert d["status"] == "ok"
    assert d["counts"] == {"reviewed": 1, "skipped": 1, "total": 2}
    assert d["reviews"][0]["stance"] == "AGREED"
    assert d["skipped"][0]["reason"] == "no_llm_router"
    assert d["read_only"] is True


def test_oracle_data_reports_staleness_without_rerun(tmp_path, monkeypatch):
    monkeypatch.setattr(oracle, "REPORT_JSON", tmp_path / "oracle_report.json")
    monkeypatch.setattr(oracle, "REPORT_MD", tmp_path / "oracle_report.md")
    monkeypatch.setattr(oracle, "DB_PATH", tmp_path / "oracle.json")
    monkeypatch.setattr(oracle, "ADVICE_DIR", tmp_path / "advices")
    empty = webui.oracle_data()
    assert empty["status"] == "no_report"
    assert empty["stale"] is True

    (oracle.REPORT_JSON).write_text(json.dumps({
        "generated": "2026-08-18T16:04:37+00:00",
        "checked": 66, "by_symbol": {"XAUUSD": {"advices": 16}},
    }), encoding="utf-8")
    (oracle.REPORT_MD).write_text("# ORACLE REPORT", encoding="utf-8")
    d = webui.oracle_data()
    assert d["status"] == "ok"
    assert d["stale"] is True
    assert d["checked"] == 66
    assert d["report_md"] == "# ORACLE REPORT"
    assert d["advices_dir_present"] is False


def test_routes_and_shell_nav_enable_all_items():
    paths = {r.path for r in webui.app.routes}
    for route in ("/zones-map", "/reversals", "/breakouts", "/pipeline",
                  "/llm-review", "/oracle", "/validation", "/replay", "/verdicts",
                  "/calibration", "/plans", "/closed", "/export", "/capital",
                  "/alerts", "/api/zones-map", "/api/pipeline", "/api/llm-review",
                  "/api/oracle", "/api/validation", "/api/replay",
                  "/api/verdicts-brier", "/api/calibration/entry-score",
                  "/api/plans", "/api/closed", "/api/export", "/api/export/{kind}",
                  "/api/capital", "/api/alerts"):
        assert route in paths, route

    shell = (ROOT / "web" / "shell.js").read_text(encoding="utf-8")
    for key, href in (
        ("shell.nav.zonesMap", "/zones-map"),
        ("shell.nav.reversals", "/reversals"),
        ("shell.nav.breakouts", "/breakouts"),
        ("shell.nav.pipeline", "/pipeline"),
        ("shell.nav.llmReview", "/llm-review"),
        ("shell.nav.oracle", "/oracle"),
        ("shell.nav.devOosHoldout", "/validation"),
        ("shell.nav.wfReplay", "/replay"),
        ("shell.nav.verdictsBrier", "/verdicts"),
        ("shell.nav.calibration", "/calibration"),
        ("shell.nav.plans", "/plans"),
        ("shell.nav.closed", "/closed"),
        ("shell.nav.export", "/export"),
        ("shell.nav.capital", "/capital"),
        ("shell.nav.alerts", "/alerts"),
    ):
        assert f'{{ key: "{key}", href: "{href}" }}' in shell, key
    low = shell.lower()
    for word in ("auto", "trading", "live"):
        assert word not in low, word

    i18n = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    for key in ("shell.page.zonesMap", "shell.page.reversals",
                "shell.page.breakouts", "shell.page.pipeline",
                "shell.page.llmReview", "shell.page.oracle",
                "shell.page.validation", "shell.page.replay",
                "shell.page.verdicts", "shell.page.calibration",
                "shell.page.plans", "shell.page.closed", "shell.page.export",
                "shell.page.capital", "shell.page.alerts"):
        assert i18n.count(f'"{key}"') == 2, key

    for page in ("zones_map.html", "reversals.html", "breakouts.html",
                 "pipeline.html", "llm_review.html", "oracle.html",
                 "validation.html", "replay.html", "verdicts.html",
                 "calibration.html", "plans.html", "closed.html", "export.html",
                 "capital.html", "alerts.html"):
        html = (ROOT / "web" / page).read_text(encoding="utf-8")
        for asset in ("/tokens.css", "/components.css", "/i18n.js",
                      "/mode.js", "/shell.js", "/strip.js"):
            assert asset in html, f"{page}: {asset}"
        assert "data-ld-strip" in html, page
        assert ":root" not in html, page


def test_validation_api_marks_stale_and_exposes_gate_override(monkeypatch):
    import liquidity_desk.core.trading_gates as trading_gates

    grid = {
        "generated": "2026-01-01T00:00:00+00:00",
        "symbols": {"XAUUSD": {
            "best": {"exp": 0.7, "trades": 42, "winrate": 28.6, "maxdd": 13.4},
            "best_oos_6m": {"exp": None, "trades": 4},
            "best_holdout_6m": {"exp": -0.67, "trades": 20, "winrate": 5.0, "maxdd": 13.4},
            "holdout_ok": False,
        }},
    }
    f9 = {
        "generated": "2026-01-02T00:00:00+00:00",
        "verdict": {"f9": "NO-GO"},
        "go_summary": {"go_count": 0, "criterion": "net_exp > 0"},
        "kill_summary": {"killed_count": 18, "alive_count": 2},
        "h70": {"status": "rejected", "verdict": "fail"},
        "costs": {"source": "assumption", "measured": False},
        "lookahead": {"all_passed": True},
        "survivorship": {"passed": True},
        "cells_count": 20,
    }
    reports = {"reports/backtest_grid.json": grid,
               "reports/f9_validation_report.json": f9,
               "reports/f9b_validation_report.json": None}
    monkeypatch.setattr(webui, "_read_json", lambda name: reports.get(name))
    monkeypatch.setattr(trading_gates, "status", lambda: {
        "XAUUSD": {"enabled": True, "reason": "override"}})
    monkeypatch.setattr(trading_gates, "holdout_override", lambda sym: (
        True, "владелец разрешил") if sym == "XAUUSD" else None)
    d = webui.validation_data()
    assert d["status"] == "ok"
    row = d["grid"]["symbols"]["XAUUSD"]
    assert d["grid"]["stale"] is True
    assert row["holdout_ok"] is False
    assert row["override"]["reason"] == "владелец разрешил"
    assert d["f9"]["verdict"]["f9"] == "NO-GO"
    assert d["f9"]["killed_count"] == 18
    assert d["f9b"]["status"] == "no_report"
    assert "measured=false" in d["note"]


def test_replay_api_reports_missing_and_exposes_walk_forward(monkeypatch):
    monkeypatch.setattr(webui, "_read_json", lambda name: None)
    assert webui.replay_data()["status"] == "no_report"

    setups = {
        "costs": {"measured": False},
        "symbols": {"XAUUSD": {"breakout_h1": {"walk_forward": {
            "windows": [{"train_n": 10, "test_n": 5}],
            "oos_summary": {"n_closed": 5, "winrate_net": 40.0, "net_exp": -0.1},
        }}}},
    }
    monkeypatch.setattr(
        webui, "_read_json",
        lambda name: setups if name == "reports/setups_backtest_report.json" else None)
    d = webui.replay_data()
    assert d["status"] == "ok"
    assert d["walk_forward"][0]["symbol"] == "XAUUSD"
    assert d["walk_forward"][0]["n_windows"] == 1
    assert d["walk_forward"][0]["oos_summary"]["n_closed"] == 5
    assert d["replay"] is None


def test_verdicts_brier_api_uses_stored_calibration(monkeypatch):
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.trading.calibration as calibration

    rec = {
        "id": "abc123", "record_type": "assistant_forecast",
        "created_at": "2026-12-24T20:00:00+00:00",
        "symbols": {"XAUUSD": {
            "bias": "short", "ai_verdict": "wait", "ai_conviction": 3,
            "hourly_outcome": {"status": "pending"},
        }},
    }
    monkeypatch.setattr(verdict_log, "list_records", lambda limit=100: {
        "count": 1, "assistant_count": 1,
        "summary": {"1": {"n": 0, "accuracy_pct": None}},
        "ai_summary": {}, "abstention_summary": {},
        "forecast_maturity": {"graded": 0, "pending_within_horizon": 1},
        "records": [rec],
    })
    monkeypatch.setattr(calibration, "report", lambda include_replay=False: {"live": {
        "brier": {"n": 10, "mean": 0.2, "uniform_reference": 0.22,
                  "skill_vs_uniform": 0.09, "low_data": False},
        "direction": {"hit_rate_pct": 60.0, "by_conviction": {}},
        "meta": {"records": 1},
    }})
    d = webui.verdicts_brier_data(limit=5)
    assert d["status"] == "ok"
    assert d["count"] == 1
    assert d["assistant_count"] == 1
    assert d["brier"]["n"] == 10
    assert d["recent"][0]["symbols"]["XAUUSD"]["direction_status"] == "pending"
    assert "не вероятность прибыли" in d["note"]


def test_entry_score_calibration_ready_or_honest_no_data(tmp_path, monkeypatch):
    empty = webui._entry_score_readiness(tmp_path / "advices")
    assert empty["status"] == "no_data"
    assert empty["advices_dir_present"] is False
    assert empty["graded_pairs"] == 0
    assert len(empty["buckets"]) == len(webui.ENTRY_SCORE_BUCKETS)
    assert all(b["low_data"] is True for b in empty["buckets"])

    advices = tmp_path / "advices"
    advices.mkdir()
    (advices / "advice_XAUUSD_1.md").write_text(
        "ВХОД-СКОР: 75/100\n", encoding="utf-8")
    ready = webui._entry_score_readiness(advices)
    assert ready["status"] == "no_data"
    assert ready["advices_dir_present"] is True
    assert ready["advice_files"] == 1
    assert ready["scored_advices"] == 1
    assert ready["graded_pairs"] == 0
    bucket = next(b for b in ready["buckets"] if b["bucket"] == "70-84")
    assert bucket["scored_advices"] == 1
    assert bucket["graded_n"] == 0

    info = webui.calibration_entry_score()
    assert info["status"] == "ok"
    assert info["entry_score"]["status"] == "no_data"


def test_plans_api_combines_forecast_and_journals(tmp_path, monkeypatch):
    import liquidity_desk.core.ui_journal as ui_journal

    import liquidity_desk.core.verdict_log as verdict_log

    rec = {
        "id": "plan1", "created_at": "2026-12-24T20:00:00+00:00",
        "model": "m", "source": "s", "forecast_horizon_hours": 24,
        "symbols": {"XAUUSD": {"bias": "short", "ai_verdict": "wait",
                               "ai_conviction": 3}},
    }
    monkeypatch.setattr(verdict_log, "latest_assistant_forecast", lambda: rec)
    from liquidity_desk.trading import projection
    monkeypatch.setattr(projection, "build_projection", lambda r: {
        "forecast_id": "plan1", "symbols": {"XAUUSD": {
            "conditional_entries": [{"side": "long", "trigger_level": 1.0}]}}})
    from liquidity_desk.trading import conditional_plan
    monkeypatch.setattr(conditional_plan, "attach_plans", lambda r: {
        **r, "symbols": {"XAUUSD": {
            "bias": "short", "ai_verdict": "wait", "ai_conviction": 3,
            "holdout_ok": False, "veto": False, "addons_allowed": 2,
            "conditional_plan": {"entry": 2.0, "stop": 2.5, "tp": 1.0,
                                 "dir": "short", "actionable": False,
                                 "source": "zone"},
        }}})
    monkeypatch.setattr(ui_journal, "payload", lambda: {"entries": [
        {"symbol": "GBPJPY", "status": "closed"}]})
    legacy = [{"symbol": "XAUUSD", "status": "open", "side": "short"}]
    monkeypatch.setattr(
        webui, "_read_json",
        lambda name: legacy if name == "var/journal.json" else None)
    d = webui.plans_data()
    assert d["status"] == "ok"
    assert d["counts"]["forecast_plans"] == 1
    assert d["counts"]["projection_entries"] == 1
    assert d["counts"]["journal_open"] == 1
    assert d["plans"][0]["conditional_plan"]["actionable"] is False
    assert d["projection"]["entries"][0]["symbol"] == "XAUUSD"
    assert d["journal_open"][0]["symbol"] == "XAUUSD"
    assert "не ордера" in d["note"]


def test_closed_api_is_honest_when_empty_and_filters_closed(monkeypatch):
    import liquidity_desk.core.ui_journal as ui_journal
    import liquidity_desk.trading.paper_engine as paper_engine

    monkeypatch.setattr(paper_engine, "snapshot", lambda: {
        "equity": 100000, "stats": {"closed": 0}, "orders": []})
    monkeypatch.setattr(ui_journal, "payload", lambda: {"entries": [], "stats": {}})
    monkeypatch.setattr(webui, "_read_json", lambda name: {
        "signals": [{"symbol": "EURUSD", "status": "win"}]}
        if name == "var/signals_log.json" else [{"status": "open"}])
    d = webui.closed_data()
    assert d["status"] == "ok"
    assert d["counts"]["closed_trades"] == 0
    assert d["counts"]["graded_signals"] == 1
    assert d["legacy_journal"]["open"] == 1

    monkeypatch.setattr(paper_engine, "snapshot", lambda: {
        "equity": 100000, "stats": {}, "orders": [
            {"symbol": "XAUUSD", "status": "closed", "closed_r": 1.5},
            {"symbol": "XAUUSD", "status": "open"}]})
    monkeypatch.setattr(ui_journal, "payload", lambda: {"entries": [
        {"symbol": "GBPJPY", "status": "closed"}], "stats": {}})
    d2 = webui.closed_data()
    assert d2["counts"]["closed_trades"] == 2
    assert d2["paper"]["closed"][0]["symbol"] == "XAUUSD"


def test_export_rows_and_csv(monkeypatch):
    import pytest
    with pytest.raises(webui.HTTPException) as err:
        webui._export_rows("nope")
    assert err.value.status_code == 404
    monkeypatch.setattr(webui, "_export_rows", lambda kind: (
        [{"a": 1, "b": {"x": 2}}, {"a": 2}], "journal") if kind == "journal"
        else ([], kind))
    manifest = webui.export_manifest()
    assert manifest["kinds"][0]["count"] == 2
    assert manifest["kinds"][0]["json"] == "/api/export/journal?format=json"

    csv_text = webui._rows_to_csv([{"a": 1, "b": {"x": 2}}, {"a": 2}])
    assert csv_text.startswith("a,b\n")
    assert '1,"{""x"": 2}"' in csv_text
    assert "\n2,\n" in csv_text

    resp = webui.export_file("journal", format="csv")
    assert resp.headers["content-disposition"].startswith(
        'attachment; filename="liquidity-desk_')
    assert b"a,b" in resp.body

    with pytest.raises(webui.HTTPException) as err:
        webui.export_file("journal", format="xml")
    assert err.value.status_code == 422


def test_capital_api_reads_limits_and_marks_costs_unmeasured(monkeypatch):
    import liquidity_desk.core.risk_guard as risk_guard
    import liquidity_desk.core.sizing as sizing
    import liquidity_desk.core.trading_gates as trading_gates
    import liquidity_desk.trading.paper_engine as paper_engine

    monkeypatch.setattr(risk_guard, "load_rules", lambda: {
        "max_week_dd_r": -5, "max_risk_pct": 2})
    monkeypatch.setattr(sizing, "load_limits", lambda: {
        "max_risk_pct": 2.0, "min_risk_pct": 0.5, "kelly_fraction": 0.25})
    monkeypatch.setattr(paper_engine, "snapshot", lambda: {
        "equity": 100000, "cash": 100000, "initial_equity": 100000,
        "realized_pnl": 0, "realized_r": 0, "stats": {}})
    monkeypatch.setattr(trading_gates, "status", lambda: {
        "XAUUSD": {"enabled": False, "reason": "holdout failed"}})
    files = {
        "config/costs.json": {"_meta": {"source": "assumption", "measured": False,
                                        "date": "2026-12-17", "note": "n"},
                              "defaults": {}, "symbols": {}},
        "config/alerts_config.json": {"equity": 10000, "risk_pct": 1},
        "var/positions.json": [],
    }
    monkeypatch.setattr(webui, "_read_json", lambda name: files.get(name))
    d = webui.capital_data()
    assert d["status"] == "ok"
    assert d["risk_guard"]["max_week_dd_r"] == -5
    assert d["costs"]["measured"] is False
    assert d["paper"]["equity"] == 100000
    assert d["open_positions"] == 0
    assert d["gates"]["XAUUSD"]["enabled"] is False
    assert "measured=false" in d["note"]


def test_alerts_api_counts_events_and_respects_limit(tmp_path, monkeypatch):
    import liquidity_desk.trading.alerts as alerts

    log = tmp_path / "alerts_log.jsonl"
    _write_lines(log, [
        json.dumps({"ts": "2026-12-24T10:00:00+00:00", "kind": "pre",
                    "sym": "XAUUSD", "sent": False}),
        "{bad json",
        json.dumps({"ts": "2026-12-24T10:05:00+00:00", "kind": "go",
                    "sym": "XAUUSD", "sent": True}),
        json.dumps({"ts": "2026-12-24T10:10:00+00:00", "kind": "cancel",
                    "sym": "XAUUSD", "sent": False}),
    ])
    monkeypatch.setattr(alerts, "LOG_PATH", log)
    monkeypatch.setattr(alerts, "load_config", lambda: {
        "live_send": True, "enabled": True, "symbols": ["XAUUSD"]})
    monkeypatch.setattr(alerts, "load_state", lambda: {})
    d = webui.alerts_api(limit=2)
    assert d["total"] == 3
    assert d["counts"]["go"] == {"total": 1, "sent": 1, "not_sent": 0}
    assert len(d["events"]) == 2
    assert d["events"][0]["kind"] == "cancel"
    assert d["config"]["live_send"] is True
    assert webui.alerts_api(limit=0)["events"] == []
