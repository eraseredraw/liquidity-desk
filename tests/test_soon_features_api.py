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


def test_routes_and_shell_nav_enable_exactly_seven_items():
    paths = {r.path for r in webui.app.routes}
    for route in ("/zones-map", "/reversals", "/breakouts", "/pipeline",
                  "/llm-review", "/oracle", "/api/zones-map", "/api/pipeline",
                  "/api/llm-review", "/api/oracle"):
        assert route in paths, route

    shell = (ROOT / "web" / "shell.js").read_text(encoding="utf-8")
    for key, href in (
        ("shell.nav.zonesMap", "/zones-map"),
        ("shell.nav.reversals", "/reversals"),
        ("shell.nav.breakouts", "/breakouts"),
        ("shell.nav.pipeline", "/pipeline"),
        ("shell.nav.llmReview", "/llm-review"),
        ("shell.nav.oracle", "/oracle"),
    ):
        assert f'{{ key: "{key}", href: "{href}" }}' in shell, key
    # Other nine «скоро» items stay disabled.
    for key in ("shell.nav.devOosHoldout", "shell.nav.wfReplay",
                "shell.nav.verdictsBrier", "shell.nav.calibration",
                "shell.nav.plans", "shell.nav.closed", "shell.nav.export",
                "shell.nav.capital", "shell.nav.alerts"):
        assert f'{{ key: "{key}" }}' in shell, key
    low = shell.lower()
    for word in ("auto", "trading", "live"):
        assert word not in low, word

    i18n = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    for key in ("shell.page.zonesMap", "shell.page.reversals",
                "shell.page.breakouts", "shell.page.pipeline",
                "shell.page.llmReview", "shell.page.oracle"):
        assert i18n.count(f'"{key}"') == 2, key

    for page in ("zones_map.html", "reversals.html", "breakouts.html",
                 "pipeline.html", "llm_review.html", "oracle.html"):
        html = (ROOT / "web" / page).read_text(encoding="utf-8")
        for asset in ("/tokens.css", "/components.css", "/i18n.js",
                      "/mode.js", "/shell.js", "/strip.js"):
            assert asset in html, f"{page}: {asset}"
        assert "data-ld-strip" in html, page
        assert ":root" not in html, page
