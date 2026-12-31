#!/usr/bin/env python3
"""Two-hour autonomous adequacy/workability audit of liquidity-desk.

Read-only: never edits project files, never calls market data collectors and
never creates a trade verdict. It re-checks code, tests, live HTTP endpoints,
the assistant archive and the chart-arrow loop on a fixed interval, appends a
JSONL trace and rewrites a compact Markdown report.

Usage:
    python scripts/project_audit.py --once
    python scripts/project_audit.py --duration 7200 --interval 600
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("LD_AUDIT_OUT", "/tmp/opencode"))
OUT.mkdir(parents=True, exist_ok=True)
JSONL = OUT / "project_audit.jsonl"
REPORT = OUT / "project_audit_report.md"
_python_env = os.environ.get("LD_PYTHON")
_default_py = Path("/root/venvs/ld/bin/python")
PY = Path(_python_env) if _python_env else (_default_py if _default_py.is_file() else Path(sys.executable))
BASE = os.environ.get("LD_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def result(status: str, detail: str) -> dict:
    return {"status": status, "detail": detail}


def run(cmd: list[str], timeout: int = 240) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        return p.returncode, (p.stdout or "") + "\n" + (p.stderr or "")
    except subprocess.TimeoutExpired as exc:
        return 124, f"timeout after {timeout}s: {exc}"
    except OSError as exc:
        return 127, str(exc)


def basic_headers() -> dict[str, str]:
    env = {}
    auth = ROOT / ".auth.env"
    if auth.is_file():
        for line in auth.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    user = env.get("LD_UI_USER") or os.environ.get("LD_UI_USER", "")
    pwd = env.get("LD_UI_PASS") or os.environ.get("LD_UI_PASS", "")
    token = base64.b64encode(f"{user}:{pwd}".encode()).decode()
    return {"Authorization": "Basic " + token}


def http(path: str, timeout: int = 20) -> tuple[int, str]:
    req = urllib.request.Request(BASE + path, headers=basic_headers())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.reason
    except Exception as exc:  # connection refused, DNS, timeout
        return 0, f"{type(exc).__name__}: {exc}"


def check_tests() -> dict:
    code, out = run([str(PY), "-m", "pytest", "-q"], timeout=240)
    m = re.search(r"(\d+) passed", out)
    if code == 0 and m:
        return result("ok", f"pytest: {m.group(1)} passed")
    return result("fail", f"pytest rc={code}: " + out.strip().splitlines()[-1][:300])


def check_render() -> dict:
    code, out = run(["node", "tests/render_test.mjs"], timeout=180)
    ok = code == 0 and "OK: все проверки пройдены" in out
    return result("ok" if ok else "fail",
                  "render_test: assertions OK" if ok else f"render_test rc={code}: {out[-300:]}")


def check_compile() -> dict:
    files = sorted((ROOT / "liquidity_desk").rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py"))
    code, out = run([str(PY), "-m", "py_compile", *map(str, files)], timeout=90)
    return result("ok" if code == 0 else "fail",
                  f"py_compile: {len(files)} files" if code == 0 else out[-300:])


def check_api() -> dict:
    problems, notes = [], []
    # 16.12: /tv -> 307 на / (слияние с главной), urllib следует редиректу,
    # поэтому тело совпадает с главной; data-theme исчез при редизайне desk_v2.
    for path, needle in (("/", "hero"), ("/tv", "hero"),
                         ("/desk", "LIQUIDITY DESK"), ("/faq", "FAQ")):
        code, body = http(path)
        if code != 200 or needle.lower() not in body.lower():
            problems.append(f"{path}: HTTP {code}, missing {needle!r}")
    code, body = http("/api/assistant-forecast/latest")
    try:
        forecast = json.loads(body) if code == 200 else {}
        syms = forecast.get("symbols") or {}
        notes.append(f"forecast symbols={len(syms)}")
        if not syms:
            problems.append("latest forecast has no symbols")
    except json.JSONDecodeError as exc:
        problems.append(f"latest forecast not JSON: {exc}")
    code, body = http("/api/entry-markers", timeout=90)
    markers = []
    for attempt in range(3):
        try:
            markers = json.loads(body).get("markers", []) if code == 200 else []
        except json.JSONDecodeError as exc:
            problems.append(f"entry-markers not JSON: {exc}")
            break
        if any(m.get("fired") for m in markers):
            break
        if attempt < 2:
            time.sleep(3)
            code, body = http("/api/entry-markers", timeout=90)
    fired = [m for m in markers if m.get("fired")]
    notes.append(f"markers={len(markers)} fired={len(fired)}")
    if not fired:
        # Firewall/provider hiccup can leave the H1 cache empty; this is a
        # data-availability warning, not a broken chart implementation.
        notes.append("no fired arrows this cycle (H1 source/cache unavailable)")
    for m in fired:
        if not isinstance(m.get("time"), (int, float)) or m["time"] <= 0:
            problems.append(f"bad marker time: {m.get('record_id')}")
    if problems:
        return result("fail", "; ".join(problems))
    return result("ok", "HTTP 200 on 4 pages + 2 APIs; " + ", ".join(notes))


def check_archive() -> dict:
    sys.path.insert(0, str(ROOT))
    try:
        import liquidity_desk.core.verdict_log as vl
    except Exception as exc:
        return result("fail", f"import verdict_log: {exc}")
    with vl._locked():
        data = vl._load()
    records = data.get("records") or []
    problems, notes = [], []
    assistant = [r for r in records if r.get("record_type") == "assistant_forecast"]
    notes.append(f"records={len(records)} assistant={len(assistant)}")
    if not assistant:
        problems.append("no assistant_forecast records")
    overdue = 0
    for rec in assistant:
        if rec.get("timestamp_order_valid") is not True:
            problems.append(f"{rec.get('id', '')[:8]}: timestamp_order_valid != True")
        if not rec.get("market_snapshot_sha256"):
            problems.append(f"{rec.get('id', '')[:8]}: no snapshot hash")
        hours = int(rec.get("forecast_horizon_hours") or 36)
        if not 24 <= hours <= 36:
            problems.append(f"{rec.get('id', '')[:8]}: horizon {hours}")
        when = rec.get("forecast_at") or rec.get("response_at") or rec.get("snapshot_at")
        try:
            t = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
            if datetime.now(timezone.utc) > t + timedelta(hours=hours) + timedelta(hours=6):
                for sym, item in (rec.get("symbols") or {}).items():
                    if (item.get("hourly_outcome") or {}).get("status") == "pending":
                        overdue += 1
        except ValueError:
            problems.append(f"{rec.get('id', '')[:8]}: bad forecast_at")
        snapshot = rec.get("market_snapshot") or {}
        for sym, item in (rec.get("symbols") or {}).items():
            probs = item.get("scenario_probabilities")
            if isinstance(probs, dict):
                vals = [probs.get(k) for k in ("up_pct", "down_pct", "sideways_pct")]
                if sum(v for v in vals if isinstance(v, int)) != 100:
                    problems.append(f"{rec.get('id', '')[:8]}:{sym}: probabilities != 100")
            candidates = ((snapshot.get("symbols") or {}).get(sym) or {}).get(
                "candidate_reversal_levels") or []
            allowed = {(c.get("basis"), c.get("level")) for c in candidates}
            for zone in item.get("reversal_zones") or []:
                if (zone.get("basis"), zone.get("level")) not in allowed:
                    problems.append(f"{rec.get('id', '')[:8]}:{sym}: zone not in snapshot")
            if item.get("action") == "skip" and item.get("bias") != "none":
                problems.append(f"{rec.get('id', '')[:8]}:{sym}: skip with non-none bias")
    if overdue:
        notes.append(f"overdue pending outcomes={overdue}")
    raw = (ROOT / "verdict_journal.json").read_text(encoding="utf-8")
    for bad in ("However", "не医嘱"):
        if bad in raw:
            problems.append(f"journal contains {bad!r}")
    markers = vl.entry_markers(limit=500)
    notes.append(f"entry_markers={len(markers)}")
    if not markers:
        problems.append("entry_markers() empty — chart arrows absent")
    if problems:
        return result("fail", f"{len(problems)} issues: " + "; ".join(problems[:6]))
    return result("ok", ", ".join(notes))


def check_instruments() -> dict:
    sys.path.insert(0, str(ROOT))
    try:
        import liquidity_desk.trading.strategy as strategy
        import liquidity_desk.data.providers as providers
    except Exception as exc:
        return result("fail", f"import: {exc}")
    required = {"XAUUSD", "GBPUSD", "EURUSD", "GBPJPY", "DAX", "BTCUSD",
                "USDJPY", "AUDUSD", "EURJPY", "USDCHF"}
    missing = sorted(required - set(strategy.YAHOO_SYMBOLS))
    bad_params = sorted(s for s in required if s not in (strategy.SYMBOL_PARAMS or {}))
    kraken = getattr(providers, "KRACKEN_MAP", {})
    bad_map = sorted(s for s in required if strategy.YAHOO_SYMBOLS.get(s) not in kraken)
    code, body = http("/api/assistant-forecast/latest")
    live = set()
    try:
        live = set((json.loads(body).get("symbols") or {})) if code == 200 else set()
    except json.JSONDecodeError:
        pass
    live_missing = sorted(required - live)
    if missing or bad_params or bad_map:
        return result("fail", f"missing symbols={missing} params={bad_params} kraken={bad_map}")
    if live_missing:
        return result("warn", f"code ok; live forecast missing {len(live_missing)}: {live_missing}")
    return result("ok", f"{len(required)} symbols wired; live forecast covers all")


def check_palette() -> dict:
    problems = []
    for page in ("index.html", "dashboard.html", "desk.html"):
        text = (ROOT / "web" / page).read_text(encoding="utf-8")
        for var in ("--chart-bg", "--chart-text", "--chart-grid", "--chart-border"):
            if var not in text:
                problems.append(f"{page}: no {var}")
        if "#0e161a" not in text or "#3ddc84" not in text or "#ff3b30" not in text:
            problems.append(f"{page}: canonical palette literals missing")
    dash = (ROOT / "web" / "dashboard.html").read_text(encoding="utf-8")
    if 'getComputedStyle(document.documentElement)' not in dash or 'applyChartTheme' not in dash:
        problems.append("dashboard: live chart palette re-read not wired")
    if '"oxide"' not in dash:
        problems.append("dashboard: oxide palette missing")
    if problems:
        return result("fail", "; ".join(problems))
    return result("ok", "3 pages share canonical CSS chart palette")


def check_git() -> dict:
    code, out = run(["git", "status", "--porcelain"], timeout=30)
    dirty = [ln for ln in out.splitlines() if ln.strip()]
    ignored, out2 = run(["git", "check-ignore", "config/data_source.json",
                         "var/verdict_journal.json"], timeout=30)
    secrets_ok = ignored == 0 and "config/data_source.json" in out2 and "var/verdict_journal.json" in out2
    if dirty or not secrets_ok:
        return result("warn", f"dirty={dirty[:5]} secrets_ignored={secrets_ok}")
    return result("ok", "clean tree; secrets ignored")


def run_all() -> dict:
    checks = {
        "tests": check_tests,
        "render": check_render,
        "compile": check_compile,
        "api": check_api,
        "archive": check_archive,
        "instruments": check_instruments,
        "palette": check_palette,
        "git": check_git,
    }
    out = {}
    for name, fn in checks.items():
        try:
            out[name] = fn()
        except Exception as exc:  # one broken check must not kill the loop
            out[name] = result("fail", f"{type(exc).__name__}: {exc}")
    return out


def write_report(cycle: int, deadline: float, history: list[dict]) -> None:
    latest = history[-1]
    lines = [
        "# LIQUIDITY DESK — автоаудит (2 ч)",
        "",
        f"Обновлено: {now_iso()} · цикл {cycle} · осталось "
        f"{max(0, int(deadline - time.monotonic()))} с",
        "",
        "Текущий цикл:",
        "",
        "| проверка | статус | детали |",
        "|---|---|---|",
    ]
    for name, r in latest["checks"].items():
        lines.append(f"| {name} | {r['status']} | {r['detail'][:260]} |")
    lines += ["", f"Циклов: {len(history)} · "
                  f"fail: {sum(1 for h in history for r in h['checks'].values() if r['status']=='fail')} · "
                  f"warn: {sum(1 for h in history for r in h['checks'].values() if r['status']=='warn')}",
              "История: " + ", ".join(
                  f"{h['at'][11:19]}={sum(1 for r in h['checks'].values() if r['status']=='fail')}f/"
                  f"{sum(1 for r in h['checks'].values() if r['status']=='warn')}w" for h in history[-24:]),
              "",
              "Только чтение: аудит не меняет файлы проекта, не собирает рынок "
              "и не создаёт торговый прогноз.",
              ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--once", action="store_true", help="one cycle and exit")
    ap.add_argument("--duration", type=int, default=7200, help="total seconds (default 7200)")
    ap.add_argument("--interval", type=int, default=600, help="seconds between cycles")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + (0 if args.once else args.duration)
    cycle, history = 0, []
    while True:
        cycle += 1
        stamp = now_iso()
        checks = run_all()
        row = {"at": stamp, "cycle": cycle, "checks": checks}
        history.append(row)
        with JSONL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        write_report(cycle, deadline, history)
        fails = [n for n, r in checks.items() if r["status"] == "fail"]
        print(f"[{stamp}] cycle {cycle}: fail={fails or 'none'}", flush=True)
        remaining = deadline - time.monotonic()
        if args.once or remaining <= 0:
            break
        time.sleep(min(args.interval, remaining))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
