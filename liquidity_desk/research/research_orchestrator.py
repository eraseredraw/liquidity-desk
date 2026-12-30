"""Phase 3 Autonomous Research Lab — orchestrator, hypotheses and safety gates.

This module turns *observed* paper/research evidence into prioritized research
tasks, testable hypotheses, controlled experiment pairs, findings and proposals.
It is deliberately deterministic, offline and paper-only:

  - no network access, no paid services, budget_usd = 0.0;
  - never imports or mutates production strategy parameters / risk limits;
  - never opens, closes or edits paper orders; caller passes read-only snapshots;
  - all registry files are append-only JSONL and fail loudly on corruption;
  - sealed HOLDOUT splits are rejected by the lab validator;
  - proposals are advisory (`production_change_allowed=False`) and require the
    existing validation pipeline + explicit human approval.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.research import research_lab as lab
from liquidity_desk.research import reversal_lab
from liquidity_desk.trading import setups_backtest as sb
from liquidity_desk.trading import strategy_intelligence as si

HERE = Path(__file__).resolve().parents[2]
REGISTRY_FILE = Path(os.environ.get(
    "LD_RESEARCH_REGISTRY", str(HERE / "var" / "research_registry.jsonl")))
CONTROL_FILE = Path(os.environ.get(
    "LD_RESEARCH_CONTROL", str(HERE / "var" / "research_control.json")))
ORCH_VERSION = "research-orchestrator-v1"
MIN_SAMPLE = lab.MIN_SAMPLE
STRATEGIES = si.SUPPORTED_STRATEGIES
NOTHING = "Research/output is paper-only diagnostics; not independent validation, " \
          "not a profitability claim, no production change. F9/F9b remain NO-GO."
_LOCK = threading.Lock()

SEVERITY_WEIGHT = {"high": 3.0, "medium": 2.0, "low": 1.0}
_HYP_IMMUTABLE = (
    "task_id", "strategy", "hypothesis_type", "research_question",
    "supporting_observations", "expected_effect", "instruments", "timeframes",
    "proposed_methodology", "required_data", "evaluation_metrics", "confounds",
    "acceptance_criteria", "rejection_criteria", "production_change_allowed",
)
_PROPOSAL_IMMUTABLE = (
    "strategy", "title", "rationale", "proposed_change",
    "production_change_allowed",
)


def _now(now=None) -> str:
    return lab._iso_now(now)


def _id(prefix: str, payload, length: int = 12) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), default=str)
    return f"{prefix}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:length]}"


def _registry_path(path: Path | str | None) -> Path:
    return Path(path) if path is not None else Path(REGISTRY_FILE)


def _control_path(path: Path | str | None) -> Path:
    return Path(path) if path is not None else Path(CONTROL_FILE)


def append_registry(record: dict, path: Path | None = None, now=None) -> dict:
    """Append one immutable record to the JSONL registry (fsync under lock)."""
    if not isinstance(record, dict) or not isinstance(record.get("record_type"), str):
        raise ValueError("registry record must be an object with record_type")
    row = copy.deepcopy(record)
    row.setdefault("saved_at", _now(now))
    target = _registry_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
    with _LOCK:
        with open(target, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
    return row


def load_registry(record_type: str | None = None, path: Path | None = None) -> list[dict]:
    """Load registry rows, failing loudly on corrupt JSON or invalid schema."""
    target = _registry_path(path)
    if not target.is_file():
        return []
    rows: list[dict] = []
    for lineno, line in enumerate(target.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"research registry line {lineno} is unreadable: {exc}") from exc
        if not isinstance(row, dict) or not isinstance(row.get("record_type"), str):
            raise ValueError(f"research registry line {lineno} has invalid schema")
        if record_type is None or row["record_type"] == record_type:
            rows.append(row)
    return rows


def latest_registry(record_type: str, id_key: str,
                    path: Path | None = None) -> list[dict]:
    """Latest version of each record id, in first-seen order."""
    order: list[str] = []
    latest: dict[str, dict] = {}
    for row in load_registry(record_type, path):
        rid = row.get(id_key)
        if not isinstance(rid, str) or not rid:
            raise ValueError(f"research registry {record_type} row misses {id_key}")
        if rid not in latest:
            order.append(rid)
        latest[rid] = row
    return [latest[rid] for rid in order]


def _content(record: dict) -> dict:
    return {k: v for k, v in record.items()
            if k not in ("record_type", "saved_at", "created_at")}


def _same_content(a: dict, b: dict) -> bool:
    return json.dumps(_content(a), ensure_ascii=False, sort_keys=True) == \
        json.dumps(_content(b), ensure_ascii=False, sort_keys=True)


def _immutable_conflict(old: dict, new: dict, immutable: tuple[str, ...]) -> str | None:
    for key in immutable:
        if json.dumps(old.get(key), ensure_ascii=False, sort_keys=True) != \
                json.dumps(new.get(key), ensure_ascii=False, sort_keys=True):
            return key
    return None


def _save_records(record_type: str, records: list[dict], id_key: str,
                  immutable: tuple[str, ...] = (), path: Path | None = None,
                  now=None) -> dict:
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    saved = skipped = 0
    latest = {row[id_key]: row for row in latest_registry(record_type, id_key, path)}
    for raw in records:
        if not isinstance(raw, dict) or not isinstance(raw.get(id_key), str) \
                or not raw[id_key]:
            raise ValueError(f"{record_type} record misses {id_key}")
        rec = copy.deepcopy(raw)
        rec["record_type"] = record_type
        rid = rec[id_key]
        if rid in latest:
            old = latest[rid]
            if _same_content(old, rec):
                skipped += 1
                continue
            field = _immutable_conflict(old, rec, immutable)
            if field is not None:
                raise ValueError(
                    f"{record_type} {rid} already exists with different {field}")
        append_registry(rec, path, now)
        rec_with_meta = {**rec, "saved_at": _now(now)}
        latest[rid] = rec_with_meta
        saved += 1
    return {"ok": True, "saved": saved, "skipped": skipped}


def save_hypotheses(hypotheses: list[dict], path: Path | None = None,
                    now=None) -> dict:
    required = ("hypothesis_id", "research_question", "strategy", "expected_effect",
                "proposed_methodology", "acceptance_criteria", "rejection_criteria")
    for hypo in hypotheses:
        if not isinstance(hypo, dict):
            raise ValueError("hypothesis must be an object")
        missing = [key for key in required if not hypo.get(key)]
        if missing:
            raise ValueError(f"hypothesis misses required fields: {', '.join(missing)}")
        if hypo["strategy"] not in STRATEGIES:
            raise ValueError(f"unknown hypothesis strategy: {hypo['strategy']!r}")
    return _save_records("hypothesis", hypotheses, "hypothesis_id",
                         _HYP_IMMUTABLE, path, now)


def save_proposals(proposals: list[dict], path: Path | None = None,
                   now=None) -> dict:
    for prop in proposals:
        if not isinstance(prop, dict) or not prop.get("proposal_id"):
            raise ValueError("proposal misses proposal_id")
        if prop.get("production_change_allowed") is not False:
            raise ValueError("proposals must have production_change_allowed=False")
    return _save_records("proposal", proposals, "proposal_id",
                         _PROPOSAL_IMMUTABLE, path, now)


def save_recommendations(recommendations: list[dict], path: Path | None = None,
                         now=None) -> dict:
    for rec in recommendations:
        if not isinstance(rec, dict) or not rec.get("recommendation_id"):
            raise ValueError("recommendation misses recommendation_id")
    return _save_records("recommendation", recommendations, "recommendation_id",
                         (), path, now)


def append_audit(event: str, payload: dict | None = None, path: Path | None = None,
                 now=None) -> dict:
    name = str(event or "").strip()
    if not name:
        raise ValueError("audit event is required")
    return append_registry({
        "record_type": "audit",
        "event": name,
        "payload": copy.deepcopy(payload or {}),
    }, path, now)


# ── Pause/resume control ────────────────────────────────────────────────────

def load_control(path: Path | None = None) -> dict:
    target = _control_path(path)
    if not target.is_file():
        return {"paused": False, "reason": "", "updated_at": None}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"research control file is unreadable: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("paused"), bool):
        raise ValueError("research control file has invalid schema")
    return raw


def set_research_paused(paused: bool, reason: str = "", *,
                        path: Path | None = None, now=None) -> dict:
    if not isinstance(paused, bool):
        raise ValueError("paused must be boolean")
    target = _control_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"paused": paused, "reason": str(reason or "").strip(),
               "updated_at": _now(now)}
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".research-ctl-",
                               suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return payload


# ── Evidence from paper snapshots / research results / attributed bars ──────

def _closed_order_perf(snapshot: dict) -> dict:
    orders = [o for o in snapshot.get("orders") or []
              if isinstance(o, dict) and o.get("status") == "closed"]
    if not orders:
        return {"profit_factor": None, "max_drawdown_r": None,
                "recovery_factor": None, "consecutive_losses_max": None}
    if any(o.get("closed_at") or o.get("opened_at") for o in orders):
        orders = sorted(orders, key=lambda o: str(o.get("closed_at")
                                                  or o.get("opened_at") or ""))
    else:
        # paper_engine.snapshot returns newest first; reverse to chronological.
        orders = list(reversed(orders))
    values = [float(o["closed_r"]) for o in orders
              if isinstance(o.get("closed_r"), (int, float))
              and not isinstance(o.get("closed_r"), bool)
              and math.isfinite(float(o["closed_r"]))]
    if not values:
        return {"profit_factor": None, "max_drawdown_r": None,
                "recovery_factor": None, "consecutive_losses_max": None}
    seq = lab._sequence_metrics(values)
    return seq


def _snapshot_signal_counts(snapshot: dict) -> dict:
    counts = (snapshot.get("stats") or {}).get("signals")
    if isinstance(counts, dict) and counts:
        return {str(k): int(v) for k, v in counts.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)}
    signals = snapshot.get("signals")
    if not isinstance(signals, list):
        return {}
    out = {"total": len(signals)}
    for sig in signals:
        if isinstance(sig, dict) and sig.get("status"):
            key = str(sig["status"])
            out[key] = out.get(key, 0) + 1
    return out


def _observed_symbols(snapshot: dict) -> list[str]:
    syms = set()
    for order in snapshot.get("orders") or []:
        if isinstance(order, dict) and order.get("symbol"):
            syms.add(str(order["symbol"]).strip().upper())
    return sorted(syms)


def _account_evidence(strategy: str, snapshot, facts: list[dict],
                      weaknesses: list[dict], n_boot: int) -> dict | None:
    source = f"paper_snapshot:{strategy}"

    def fact(kind: str, statement: str, value=None, observed: bool = True) -> str:
        fid = _id("F", {"strategy": strategy, "kind": kind, "statement": statement})
        facts.append({"fact_id": fid, "strategy": strategy, "kind": kind,
                      "statement": statement, "value": value, "source": source,
                      "observed": observed})
        return fid

    def weakness(category: str, severity: str, description: str,
                 refs: list[str]) -> None:
        wid = _id("W", {"strategy": strategy, "category": category})
        weaknesses.append({"weakness_id": wid, "strategy": strategy,
                           "category": category, "severity": severity,
                           "description": description,
                           "evidence_refs": list(dict.fromkeys(refs))})

    if snapshot is None:
        ref = fact("no_paper_snapshot",
                   f"{strategy}: read-only снимок paper-счёта не передан; "
                   "результаты и просадка не оцениваются", observed=False)
        weakness("MISSING_PAPER_EVIDENCE", "medium",
                 f"{strategy}: нет paper-снимка для фактического анализа", [ref])
        return None
    if not isinstance(snapshot, dict):
        ref = fact("invalid_paper_snapshot",
                   f"{strategy}: paper-снимок имеет неверный формат", observed=False)
        weakness("MISSING_PAPER_EVIDENCE", "medium",
                 f"{strategy}: paper-снимок невалиден", [ref])
        return None

    diag = si.account_diagnostics(snapshot, n_boot=n_boot)
    perf = _closed_order_perf(snapshot)
    signals = _snapshot_signal_counts(snapshot)
    symbols = _observed_symbols(snapshot)
    n = int(diag.get("n") or 0)
    refs_n = [fact("closed_trades", f"{strategy}: закрытых paper-сделок {n}",
                   {"n": n, "open": diag.get("open"), "symbols": symbols})]
    if n == 0:
        refs_n.append(fact("no_closed_trades",
                           f"{strategy}: нет закрытых paper-сделок; "
                           "ожидание/просадка не измеримы"))
        weakness("NO_SAMPLE", "medium",
                 f"{strategy}: нет закрытых сделок", refs_n)
    elif n < MIN_SAMPLE:
        refs_n.append(fact("insufficient_sample",
                           f"{strategy}: выборка {n} < {MIN_SAMPLE}; "
                           "статистически значимый вывод невозможен"))
        weakness("INSUFFICIENT_SAMPLE", "medium",
                 f"{strategy}: недостаточный размер выборки ({n}<{MIN_SAMPLE})",
                 refs_n)
    else:
        avg_r = diag.get("avg_r")
        pf = diag.get("profit_factor")
        boot = diag.get("avg_r_bootstrap_95")
        refs_n.append(fact(
            "performance_summary",
            f"{strategy}: n={n}, avg_r={avg_r}, PF={pf}, "
            f"winrate={diag.get('winrate_pct')}%, bootstrap95={boot}",
            {"avg_r": avg_r, "profit_factor": pf, "n": n,
             "winrate_pct": diag.get("winrate_pct"), "bootstrap_95": boot}))
        if avg_r is not None and avg_r <= 0:
            ref = fact("negative_expectancy_net",
                       f"{strategy}: средний net R <= 0 ({avg_r}) на n={n}",
                       {"avg_r": avg_r, "n": n})
            weakness("NEGATIVE_EXPECTANCY", "high",
                     f"{strategy}: отрицательное/нулевое net expectancy на закрытых сделках",
                     [ref])
            if diag.get("avg_gross_r") is not None and diag["avg_gross_r"] > 0:
                ref2 = fact("cost_dependent_edge",
                            f"{strategy}: gross avg R {diag.get('avg_gross_r')} > 0, "
                            f"но net {avg_r} <= 0 при оценочных издержках",
                            {"avg_gross_r": diag.get("avg_gross_r"), "avg_r": avg_r})
                weakness("COST_DEPENDENT", "high",
                         f"{strategy}: преимущество не выживает после издержек", [ref2])
        if diag.get("stress_2x_cost_net_r") is not None and diag["stress_2x_cost_net_r"] <= 0:
            ref = fact("cost_2x_stress_negative",
                       f"{strategy}: при 2x издержках stress net R = "
                       f"{diag.get('stress_2x_cost_net_r')} <= 0",
                       {"stress_2x_cost_net_r": diag.get("stress_2x_cost_net_r")})
            weakness("COST_STRESS", "medium",
                     f"{strategy}: результат не выдерживает удвоение издержек", [ref])
        if pf is not None and pf < 1.0:
            ref = fact("profit_factor_below_one",
                       f"{strategy}: profit factor {pf} < 1 на n={n}",
                       {"profit_factor": pf})
            weakness("WEAK_PROFIT_FACTOR", "medium",
                     f"{strategy}: profit factor ниже 1", [ref])
        dd = perf.get("max_drawdown_r")
        streak = perf.get("consecutive_losses_max")
        if (dd is not None and dd >= 6.0) or (streak is not None and streak >= 5):
            ref = fact("drawdown_or_streak",
                       f"{strategy}: max drawdown {dd}R, max losing streak {streak}",
                       {"max_drawdown_r": dd, "consecutive_losses_max": streak})
            weakness("DRAWDOWN_STREAK", "high" if strategy == "lot_acceleration" else "medium",
                     f"{strategy}: повышенная просадка/серия убытков", [ref])
    total_sig = signals.get("total", 0)
    rejected = signals.get("rejected", 0) + signals.get("missed", 0) + signals.get("expired", 0)
    if total_sig >= 10 and rejected / max(total_sig, 1) >= 0.5:
        ref = fact("signal_attrition",
                   f"{strategy}: {rejected}/{total_sig} сигналов rejected/missed/expired",
                   {"total": total_sig, "rejected_missed_expired": rejected,
                    "counts": signals})
        weakness("SIGNAL_ATTRITION", "medium",
                 f"{strategy}: высокая доля нереализованных сигналов", [ref])
    # Rolling degradation state feeds the explicit advisory research/governance
    # lifecycle; it is observation only and never changes strategy or limits.
    from liquidity_desk.trading import strategy_research as sres
    degradation = sres.degradation_monitor(snapshot)
    state = degradation.get("state")
    if state in ("WARNING", "DEGRADED", "SUSPENDED"):
        severity = "high" if state in ("DEGRADED", "SUSPENDED") else "medium"
        ref = fact("degradation_state",
                   f"{strategy}: degradation_monitor state={state}, "
                   f"reasons={degradation.get('reasons') or []}, "
                   f"flags={degradation.get('flags') or []}",
                   {"state": state,
                    "reasons": list(degradation.get("reasons") or []),
                    "flags": list(degradation.get("flags") or []),
                    "n": degradation.get("n"),
                    "sample_sufficient": degradation.get("sample_sufficient"),
                    "rolling": degradation.get("rolling"),
                    "no_auto_change": True,
                    "production_change_allowed": False})
        weakness("STRATEGY_DEGRADATION", severity,
                 f"{strategy}: rolling degradation state={state} требует "
                 "advisory governance review без автоматического изменения",
                 [ref])
    return {"diagnostics": diag, "performance": perf, "signals": signals,
            "symbols": symbols, "degradation": degradation}


def _experiment_evidence(results: list[dict], facts: list[dict],
                         weaknesses: list[dict]) -> dict:
    def fact(kind: str, statement: str, value=None, strategy: str | None = None,
             source: str = "research_results") -> str:
        fid = _id("F", {"strategy": strategy, "kind": kind, "statement": statement})
        facts.append({"fact_id": fid, "strategy": strategy or "cross_strategy",
                      "kind": kind, "statement": statement, "value": value,
                      "source": source, "observed": True})
        return fid

    summary = lab.results_summary(results)
    if not results:
        ref = fact("no_experiments",
                   "Зарегистрированных research-прогонов ещё нет")
        weaknesses.append({
            "weakness_id": _id("W", {"strategy": "both", "category": "NO_RESEARCH_DATA"}),
            "strategy": "both", "category": "NO_RESEARCH_DATA", "severity": "medium",
            "description": "нет воспроизводимых research-прогонов",
            "evidence_refs": [ref]})
        return summary
    fact("experiment_runs",
         f"Research runs: {summary['runs']}, verdicts={summary['by_verdict']}",
         summary["by_verdict"])
    candidates = [r for r in results
                  if r.get("verdict") == "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"]
    if candidates:
        for row in candidates:
            fact("candidate_edge_paper_only",
                 f"{row.get('experiment_id')}: paper-only кандидат "
                 f"({row.get('strategy')}, {row.get('symbol')}); не независимая валидация",
                 {"run_id": row.get("run_id"), "strategy": row.get("strategy")},
                 strategy=row.get("strategy"))
    else:
        fact("no_candidate_edge",
             f"Среди {len(results)} прогонов нет кандидата с положительным "
             "bootstrap-интервалом; неудачные результаты сохранены", {"runs": len(results)})
    inv = [r for r in results
           if r.get("verdict") in ("INSUFFICIENT_SAMPLE", "NO_TRADES")]
    if inv:
        fact("inconclusive_runs",
             f"{len(inv)} прогонов недостаточны по выборке/сделкам и требуют решения",
             {"run_ids": [r.get("run_id") for r in inv[:20]]})
    return summary


def _regime_evidence(market_bars, provenance, facts: list[dict]) -> dict:
    out = {}
    if not isinstance(market_bars, dict):
        return out
    prov_all = provenance if isinstance(provenance, dict) else {}
    for symbol in sorted(market_bars):
        bars = market_bars.get(symbol)
        prov = prov_all.get(symbol)
        clean, err = lab._validated_bars(bars)
        prov_ok, perr = lab._validated_provenance(prov, symbol)
        if err is not None or perr is not None:
            out[symbol] = {"status": "rejected",
                           "reason": (err or perr).get("reason")}
            facts.append({
                "fact_id": _id("F", {"symbol": symbol, "kind": "data_rejected",
                                     "reason": out[symbol]["reason"]}),
                "strategy": "cross_strategy", "kind": "data_rejected",
                "statement": f"{symbol}: данные/атрибуция отклонены fail-closed: "
                             f"{out[symbol]['reason']}",
                "value": None, "source": "fail_closed", "observed": True})
            continue
        counts: dict[str, int] = {}
        windows = 0
        for start in range(0, len(clean) - 120 + 1, 120):
            label = si.classify_regime(clean[start:start + 120])["regime"]
            counts[label] = counts.get(label, 0) + 1
            windows += 1
        out[symbol] = {"status": "ok", "provider": prov_ok["provider"],
                       "regime_counts": dict(sorted(counts.items())),
                       "windows": windows, "diagnostic_only": True}
        facts.append({
            "fact_id": _id("F", {"symbol": symbol, "kind": "regime_distribution",
                                 "counts": counts}),
            "strategy": "cross_strategy", "kind": "regime_distribution",
            "statement": f"{symbol}: диагностическое распределение режимов {counts} "
                         f"(provider={prov_ok['provider']}, diagnostic_only)",
            "value": {"symbol": symbol, "regime_counts": dict(sorted(counts.items())),
                      "provider": prov_ok["provider"], "windows": windows},
            "source": f"attributed_bars:{symbol}", "observed": True})
    return out


_QUESTIONS = {
    "NO_SAMPLE": "Собрать достаточную выборку закрытых paper-сделок для {strategy} и проверить net expectancy?",
    "INSUFFICIENT_SAMPLE": "Что покажет net expectancy {strategy} после набора >=30 закрытых paper-сделок?",
    "NEGATIVE_EXPECTANCY": "Объясняется ли отрицательная net expectancy {strategy} правилом входа или издержками?",
    "COST_DEPENDENT": "Сохраняет ли {strategy} положительное ожидание при измеренных издержках, если gross > 0, а net <= 0?",
    "COST_STRESS": "Выдерживает ли {strategy} стресс-тест удвоения издержек?",
    "WEAK_PROFIT_FACTOR": "Является ли profit factor < 1 для {strategy} устойчивым или следствием малой выборки/режима?",
    "DRAWDOWN_STREAK": "Можно ли ограничить просадку и серию убытков {strategy} без мартингейла и без ослабления Risk Engine?",
    "SIGNAL_ATTRITION": "Не теряется ли полезный сигнал {strategy} из-за отказов/просрочек при текущих гейтах?",
    "MISSING_PAPER_EVIDENCE": "Какой фактический paper-профиль у {strategy} сейчас, без домысливания результатов?",
    "NO_RESEARCH_DATA": "Какие базовые проверяемые гипотезы для {strategy} прогнать первыми на атрибутированных DEV-данных?",
    "STRATEGY_DEGRADATION": "Что вызвало rolling-деградацию {strategy} и какой advisory governance review нужен до любых изменений?",
}
_TYPES = {
    "NO_SAMPLE": "forward_paper_sample",
    "INSUFFICIENT_SAMPLE": "forward_paper_sample",
    "NEGATIVE_EXPECTANCY": "entry_rule_robustness",
    "COST_DEPENDENT": "cost_sensitivity",
    "COST_STRESS": "cost_sensitivity",
    "WEAK_PROFIT_FACTOR": "entry_rule_robustness",
    "DRAWDOWN_STREAK": "risk_containment",
    "SIGNAL_ATTRITION": "gate_attrition",
    "MISSING_PAPER_EVIDENCE": "collect_evidence",
    "NO_RESEARCH_DATA": "baseline_experiment",
    "STRATEGY_DEGRADATION": "degradation_review",
}


def _task_from_weakness(strategy: str, category: str, severity: str,
                        refs: list[str], facts_by_id: dict, evidence: dict) -> dict:
    cat = category if category in _QUESTIONS else "INSUFFICIENT_SAMPLE"
    info_value = {"high": 0.8, "medium": 0.55, "low": 0.3}[severity]
    scope = evidence.get("accounts", {}).get(strategy) or {}
    symbols = [s for s in (scope.get("symbols") or [])
               if s in reversal_lab.SPECS]
    if not symbols:
        symbols = ["GBPJPY", "EURUSD", "XAUUSD", "BTCUSD"]
    practical = 0.9 if scope else 0.65
    score = round(SEVERITY_WEIGHT[severity] * 20 * 0.6
                  + info_value * 10 + practical * 5, 2)
    question = _QUESTIONS[cat].format(strategy=strategy)
    task = {
        "task_id": _id("T", {"strategy": strategy, "category": cat}),
        "strategy": strategy,
        "category": cat,
        "hypothesis_type": _TYPES[cat],
        "research_question": question,
        "severity": severity,
        "expected_information_value": info_value,
        "practical_relevance": practical,
        "priority_score": score,
        "reason": f"{cat}: " + "; ".join(
            facts_by_id.get(ref, {}).get("statement", ref) for ref in refs[:3]),
        "evidence_refs": list(dict.fromkeys(refs)),
        "instruments": symbols,
        "timeframes": ["1h"],
        "status": "OPEN",
    }
    return task


def analyze_evidence(single_snapshot=None, lot_snapshot=None, *,
                     market_bars=None, provenance=None, results: list[dict] | None = None,
                     n_boot: int = 500) -> dict:
    """Deterministic observed-fact analysis for the two independent strategies."""
    rows = list(results or [])
    facts: list[dict] = []
    weaknesses: list[dict] = []
    accounts: dict[str, dict] = {}
    for strategy, snapshot in (("single_entry", single_snapshot),
                               ("lot_acceleration", lot_snapshot)):
        info = _account_evidence(strategy, snapshot, facts, weaknesses, n_boot)
        if info is not None:
            accounts[strategy] = info
    if isinstance(single_snapshot, dict) and isinstance(lot_snapshot, dict):
        cmp = si.compare_accounts(single_snapshot, lot_snapshot, n_boot=n_boot)
        facts.append({
            "fact_id": _id("F", {"kind": "account_comparison",
                                 "verdict": cmp["verdict"],
                                 "window": cmp.get("common_window")}),
            "strategy": "cross_strategy", "kind": "account_comparison",
            "statement": (f"Сравнение paper-счетов: {cmp['verdict']}, "
                          f"same_symbols={cmp.get('same_symbols')}, "
                          f"leader_by_avg_r={cmp.get('leader_by_avg_r')}"),
            "value": {"verdict": cmp["verdict"],
                      "common_window": cmp.get("common_window"),
                      "same_symbols": cmp.get("same_symbols"),
                      "leader_by_avg_r": cmp.get("leader_by_avg_r")},
            "source": "paper_snapshots:comparison", "observed": True})
        if cmp.get("common_window") is None and accounts:
            weakness_ref = facts[-1]["fact_id"]
            weaknesses.append({
                "weakness_id": _id("W", {"strategy": "cross_strategy",
                                         "category": "NO_COMMON_WINDOW"}),
                "strategy": "cross_strategy", "category": "NO_COMMON_WINDOW",
                "severity": "low",
                "description": "нет общего окна закрытых сделок для сравнения счетов",
                "evidence_refs": [weakness_ref]})
    summary = _experiment_evidence(rows, facts, weaknesses)
    regimes = _regime_evidence(market_bars, provenance, facts)
    facts_by_id = {f["fact_id"]: f for f in facts}
    grouped: dict[tuple[str, str], dict] = {}
    for weak in weaknesses:
        targets = list(STRATEGIES) if weak["strategy"] == "both" else [weak["strategy"]]
        for strategy in targets:
            key = (strategy, weak["category"])
            if key not in grouped:
                grouped[key] = {"strategy": strategy, "category": weak["category"],
                                "severity": weak["severity"],
                                "refs": list(weak["evidence_refs"])}
            else:
                if SEVERITY_WEIGHT[weak["severity"]] > SEVERITY_WEIGHT[grouped[key]["severity"]]:
                    grouped[key]["severity"] = weak["severity"]
                grouped[key]["refs"].extend(weak["evidence_refs"])
    evidence = {"accounts": accounts, "comparison": (
                    si.compare_accounts(single_snapshot, lot_snapshot, n_boot=n_boot)
                    if isinstance(single_snapshot, dict) and isinstance(lot_snapshot, dict)
                    else None),
                "regimes": regimes}
    tasks = [_task_from_weakness(strategy, category, item["severity"],
                                 item["refs"], facts_by_id, evidence)
             for (strategy, category), item in grouped.items()]
    # Always have at least one evidence-collection task per strategy without snapshot.
    for strategy in STRATEGIES:
        if strategy not in accounts and not any(t["strategy"] == strategy for t in tasks):
            ref = next((f["fact_id"] for f in facts
                        if f["strategy"] == strategy and f["kind"] == "no_paper_snapshot"),
                       None)
            if ref:
                tasks.append(_task_from_weakness(
                    strategy, "MISSING_PAPER_EVIDENCE", "medium", [ref],
                    facts_by_id, evidence))
    tasks = _prioritize_tasks(tasks)
    return {"facts": facts, "weaknesses": weaknesses, "tasks": tasks,
            "accounts": accounts, "regimes": regimes, "results_summary": summary,
            "observed_only": True, "note": NOTHING}


def _prioritize_tasks(tasks: list[dict]) -> list[dict]:
    return sorted(tasks, key=lambda t: (-float(t.get("priority_score") or 0.0),
                                        str(t.get("task_id") or "")))


def prioritize_tasks(tasks: list[dict]) -> list[dict]:
    """Sort tasks by expected information value and practical relevance."""
    return _prioritize_tasks(copy.deepcopy(list(tasks or [])))


# ── Hypotheses ──────────────────────────────────────────────────────────────

def _hypothesis_template(task: dict, evidence: dict) -> dict:
    facts_by_id = {f["fact_id"]: f for f in evidence.get("facts") or []}
    obs = [{"fact_id": fid,
            "statement": facts_by_id.get(fid, {}).get("statement", ""),
            "source": facts_by_id.get(fid, {}).get("source", ""),
            "observed": True}
           for fid in task.get("evidence_refs") or [] if fid in facts_by_id]
    cat = task["category"]
    strategy = task["strategy"]
    q = task["research_question"]
    if cat in ("COST_DEPENDENT", "COST_STRESS"):
        expected = ("Удвоение оценочных издержек сохранит или снизит net expectancy; "
                    "если знак меняется — преимущество считается незащищённым.")
        method = ("Парный controlled experiment на одном dataset fingerprint: "
                  "control cost_mult=1.0 и experimental cost_mult=2.0, меняется "
                  "только один фактор; одинаковые seed/n_boot; bootstrap CI и Holm.")
        accept = ["На том же наборе данных experimental остаётся >0 при n>=30",
                  "bootstrap 95% lower > 0 и поправка на множественность не отвергает H0"]
        reject = ["experimental exp_atr <= 0 при 2x издержках",
                  "выборка <30 или bootstrap включает 0"]
        required = "Атрибутированные 1h OHLC бары выбранного инструмента >=120; cost-модель lock_grid SPECS."
    elif cat in ("NEGATIVE_EXPECTANCY", "WEAK_PROFIT_FACTOR", "NO_RESEARCH_DATA"):
        expected = ("Сравнение фиксированных правил входа при одинаковых издержках, "
                    "таймфрейме и горизонте покажет, есть ли устойчивая разница, "
                    "а не шум/подгонка.")
        method = ("Парный controlled experiment: control rule=donch24, experimental "
                  "rule=st10x2; tp/sl/horizon/cost/seed идентичны; DEV-срез по "
                  "времени; затем отдельный OOS-прогон без подгонки.")
        accept = ["experimental > control по net exp_atr на DEV при n>=30",
                  "bootstrap 95% lower experimental > 0",
                  "знак сохраняется на хронологическом OOS-срезе (отдельный прогон)"]
        reject = ["разница <= 0 или bootstrap включает 0",
                  "улучшение только на OOS/в одном режиме", "n<30"]
        required = "Атрибутированные 1h OHLC бары >=120 для DEV и OOS; cost_mult фиксирован."
    elif cat in ("DRAWDOWN_STREAK",):
        expected = ("Ограничение риска после серии убытков/просадки снизит max drawdown "
                    "без мартингейла и без ухудшения net expectancy.")
        method = ("Read-only анализ paper-сделок lot_acceleration; сравнение текущего "
                  "риск-профиля с гипотетическим throttle только как research-предложение; "
                  "изменение production-лимитов запрещено.")
        accept = ["На достаточной paper-выборке throttle снижает max_dd/streak",
                  "net expectancy не деградирует статистически значимо",
                  "Risk Engine остаётся финальным veto"]
        reject = ["любая форма увеличения риска после убытков (мартингейл)",
                  "нет независимого подтверждения на OOS/forward paper"]
        required = "Закрытые paper-сделки lot_acceleration с closed_r и временем закрытия."
    elif cat in ("SIGNAL_ATTRITION",):
        expected = ("Часть сигналов теряется на детерминированных гейтах; анализ причин "
                    "покажет, является ли потеря полезной фильтрацией или ошибкой данных.")
        method = ("Read-only разбор rejected/missed/expired сигналов из paper snapshot; "
                  "сверка с quality/data provenance; без автоматического ослабления Risk Engine.")
        accept = ["Причины отказов классифицированы и подтверждены логами",
                  "предложение не ослабляет Risk Engine и проходит валидацию отдельно"]
        reject = ["ослабление risk/quality гейтов без доказательств", "нет данных о причинах"]
        required = "Paper snapshot с signals и reasons; атрибуция данных."
    elif cat in ("MISSING_PAPER_EVIDENCE",):
        expected = ("Read-only снимок paper-счёта даст фактические метрики без подмены данных.")
        method = ("Получить snapshot(strategy) без записи; пересчитать diagnostics и "
                  "зафиксировать наблюдения; ничего не менять в paper state.")
        accept = ["Snapshot получен и метрики воспроизводимы", "source указан как paper_snapshot"]
        reject = ["данные отсутствуют или невалидны", "выводы сделаны без снимка"]
        required = "Доступ к read-only бумажному снапшоту счёта."
    elif cat == "NO_COMMON_WINDOW":
        expected = ("Расширение наблюдения даст пересекающееся окно для честного сравнения.")
        method = ("Продолжить forward paper наблюдение обоих счетов; сравнение только на "
                  "общем окне и одинаковых издержках.")
        accept = ["Появилось общее окно закрытых сделок", "same_symbols=True или различия объяснены"]
        reject = ["сравнение на разных окнах/символах", "вывод о превосходстве по одной метрике"]
        required = "Закрытые paper-сделки обоих счетов с временными метками."
    elif cat == "STRATEGY_DEGRADATION":
        expected = ("Rolling degradation review установит причину WARNING/DEGRADED/SUSPENDED "
                    "и оформит advisory governance-запись; production не меняется автоматически.")
        method = ("Read-only разбор recent vs baseline из degradation_monitor: reasons/flags, "
                  "rolling avg/PF/DD/streak, проверка издержек и данных; при подтверждении "
                  "причины — governance запись PROPOSED_NOT_APPLIED с rollback-конфигом и "
                  "validation_required; без ослабления Risk Engine. Для проверки гипотезы "
                  "о cost-триггере — существующий evaluator в preregistered паре "
                  "control cost_mult=1.0 vs experimental cost_mult=2.0.")
        accept = ["Причина деградации подтверждена observed evidence",
                  "Любое изменение оформлено как governance запись PROPOSED_NOT_APPLIED, "
                  "не применено автоматически",
                  "Risk Engine остаётся финальным veto"]
        reject = ["автоматическое изменение параметров/лимитов",
                  "ослабление Risk Engine или quality-гейтов",
                  "вывод о деградации без учёта sample_sufficient=false"]
        required = "Read-only paper snapshot с closed_r, cost_r, временем закрытия и signals."
    else:  # forward_paper_sample
        expected = ("После >=30 независимых закрытых paper-сделок net expectancy и "
                    "bootstrap CI позволят отличить ноль от кандидата на преимущество.")
        method = ("Forward paper наблюдение без настройки параметров; расчёт avg_r, PF, "
                  "max DD, consecutive losses, bootstrap 95% CI; только затем OOS-проверка.")
        accept = ["n>=30 закрытых сделок в paper",
                  "bootstrap 95% lower avg_r > 0 при фиксированных издержках",
                  "результат воспроизводится на независимом OOS/forward периоде"]
        reject = ["n<30", "bootstrap включает 0", "параметры изменены после просмотра исхода"]
        required = "Read-only paper snapshot с закрытыми сделками и cost attribution."
    observed_facts = obs
    assumptions = [
        "Издержки в paper/research — оценочные (measured=false, source=assumption).",
        "Данные 1h; финальность/полнота баров проверяется вызывающей стороной и fail-closed.",
        "Инструменты по умолчанию — гипотеза для теста, если в снимке нет фактических символов.",
        "HOLDOUT остаётся sealed и не используется для проверки этой гипотезы.",
    ]
    payload = {
        "task_id": task["task_id"],
        "strategy": strategy,
        "hypothesis_type": task["hypothesis_type"],
        "research_question": q,
        "supporting_observations": observed_facts,
        "observed_facts": observed_facts,
        "assumptions": assumptions,
        "expected_effect": expected,
        "instruments": list(task.get("instruments") or []),
        "timeframes": list(task.get("timeframes") or ["1h"]),
        "proposed_methodology": method,
        "required_data": required,
        "evaluation_metrics": [
            "net_expectancy_ATR_R", "bootstrap_95_CI", "profit_factor",
            "max_drawdown_r", "recovery_factor", "consecutive_losses_max",
            "sample_size", "cost_2x_stress", "stability_halves",
            "by_regime_diagnostic"],
        "confounds": [
            "малый размер выборки", "рыночный режим/период",
            "оценочные spread/commission без measured bid/ask/slippage",
            "множественное тестирование при переборе правил",
            "перекрытие сигналов/автокорреляция"],
        "acceptance_criteria": accept,
        "rejection_criteria": reject,
        "priority_score": task["priority_score"],
        "expected_information_value": task["expected_information_value"],
        "practical_relevance": task["practical_relevance"],
        "status": "PROPOSED",
        "experiment_ids": [],
        "production_change_allowed": False,
        "validation_required": True,
        "created_at": _now(),
    }
    payload["hypothesis_id"] = _id("H", {
        "strategy": strategy, "hypothesis_type": task["hypothesis_type"],
        "research_question": q})
    return payload


def generate_hypotheses(evidence: dict) -> list[dict]:
    """Create explicit, testable hypotheses from observed tasks only."""
    tasks = prioritize_tasks(evidence.get("tasks") or [])
    seen: set[str] = set()
    out: list[dict] = []
    for task in tasks:
        hyp = _hypothesis_template(task, evidence)
        if hyp["hypothesis_id"] in seen:
            continue
        seen.add(hyp["hypothesis_id"])
        out.append(hyp)
    return out


# ── Experiment design and comparison ────────────────────────────────────────

def validate_experiment_pair(control: dict, experimental: dict) -> dict:
    """Verify a controlled pair differs by exactly one experimental factor."""
    ctrl, err_c = lab._validate_spec(control)
    exp, err_e = lab._validate_spec(experimental)
    if err_c is not None:
        return {"ok": False, "reason": f"control rejected: {err_c['reason']}"}
    if err_e is not None:
        return {"ok": False, "reason": f"experimental rejected: {err_e['reason']}"}
    for field in ("kind", "symbol", "split", "seed", "n_boot", "strategy"):
        if ctrl[field] != exp[field]:
            return {"ok": False, "reason": f"paired experiments must share {field}"}
    keys = sorted(set(ctrl["params"]) | set(exp["params"]))
    changed = [k for k in keys if ctrl["params"].get(k) != exp["params"].get(k)]
    if len(changed) != 1:
        return {"ok": False,
                "reason": f"pair must change exactly one major factor, changed={changed}"}
    roles = (ctrl["design"]["role"], exp["design"]["role"])
    if roles not in (("control", "experimental"), ("exploratory", "exploratory")):
        return {"ok": False, "reason": f"design roles must be control/experimental, got {roles}"}
    return {"ok": True, "changed_fields": changed, "factor": changed[0],
            "control": ctrl, "experimental": exp}


def design_experiment_pair(base_spec: dict, factor: str, experimental_value, *,
                           experiment_id: str, hypothesis_id: str = "") -> dict:
    """Create a preregistered control/experimental pair changing one factor."""
    if not isinstance(base_spec, dict) or not isinstance(base_spec.get("params"), dict):
        return {"ok": False, "reason": "base_spec with params object is required"}
    eid = str(experiment_id or "").strip()
    if not eid:
        return {"ok": False, "reason": "experiment_id required"}
    if factor not in base_spec["params"]:
        return {"ok": False, "reason": f"factor {factor!r} absent in base params"}
    ctrl = copy.deepcopy(base_spec)
    ctrl["experiment_id"] = f"{eid}-control"
    ctrl.setdefault("hypothesis_id", hypothesis_id)
    ctrl.setdefault("design", {})
    ctrl["design"] = {**ctrl["design"], "role": "control", "pair_id": eid,
                      "factor": factor}
    exp = copy.deepcopy(ctrl)
    exp["experiment_id"] = eid
    exp["params"][factor] = experimental_value
    exp["design"] = {**exp["design"], "role": "experimental", "pair_id": eid,
                     "factor": factor}
    check = validate_experiment_pair(ctrl, exp)
    if not check["ok"]:
        return check
    return {"ok": True, "pair_id": eid, "factor": factor,
            "control": ctrl, "experimental": exp}


def compare_runs(control_row: dict, experimental_row: dict) -> dict:
    """Compare two completed runs; requires identical dataset fingerprint."""
    if not isinstance(control_row, dict) or not isinstance(experimental_row, dict):
        return {"ok": False, "reason": "two result rows are required"}
    if control_row.get("dataset_fingerprint") != experimental_row.get("dataset_fingerprint"):
        return {"ok": False, "reason": "runs use different datasets"}
    for field in ("kind", "symbol", "split", "seed"):
        if control_row.get(field) != experimental_row.get(field):
            return {"ok": False, "reason": f"runs differ in {field}"}
    kind = control_row.get("kind")
    metric_key = {"reversal_payoff": "exp_atr", "reversion_forward": "mean_atr"}.get(kind)
    if metric_key is None:
        return {"ok": False, "reason": f"kind {kind!r} is diagnostic/not comparable"}
    changed = [k for k in sorted(set(control_row.get("params") or {})
                                 | set(experimental_row.get("params") or {}))
               if (control_row.get("params") or {}).get(k)
               != (experimental_row.get("params") or {}).get(k)]
    if len(changed) != 1:
        return {"ok": False, "reason": f"completed pair changes {changed}, not one factor"}
    c_met = control_row.get("metrics") or {}
    e_met = experimental_row.get("metrics") or {}
    c_val, e_val = c_met.get(metric_key), e_met.get(metric_key)
    if not isinstance(c_val, (int, float)) or not isinstance(e_val, (int, float)):
        return {"ok": False, "reason": "estimate metric missing"}
    c_n = int(control_row.get("n") or 0)
    e_n = int(experimental_row.get("n") or 0)
    c_ci = c_met.get("bootstrap_95")
    e_ci = e_met.get("bootstrap_95")
    c_p, e_p = c_met.get("p_value_one_sided"), e_met.get("p_value_one_sided")
    enough = c_n >= MIN_SAMPLE and e_n >= MIN_SAMPLE
    delta = round(float(e_val) - float(c_val), 4)
    credible = bool(enough and delta > 0
                    and isinstance(e_ci, list) and len(e_ci) == 2
                    and isinstance(e_ci[0], (int, float)) and e_ci[0] > 0
                    and isinstance(e_p, (int, float)) and e_p <= 0.05)
    if not enough:
        verdict = "INCONCLUSIVE_INSUFFICIENT_SAMPLE"
    elif credible:
        verdict = "CANDIDATE_IMPROVEMENT_PAPER_ONLY_NOT_APPROVED"
    elif delta > 0:
        verdict = "IMPROVEMENT_NOT_STATISTICALLY_CREDIBLE"
    else:
        verdict = "NO_IMPROVEMENT_PROVEN"
    return {
        "ok": True,
        "kind": kind,
        "metric": metric_key,
        "control_run_id": control_row.get("run_id"),
        "experimental_run_id": experimental_row.get("run_id"),
        "dataset_fingerprint": control_row.get("dataset_fingerprint"),
        "same_dataset": True,
        "changed_fields": changed,
        "factor": changed[0],
        "n": {"control": c_n, "experimental": e_n},
        "estimate": {"control": c_val, "experimental": e_val},
        "delta": delta,
        "bootstrap_95": {"control": c_ci, "experimental": e_ci},
        "p_value_one_sided": {"control": c_p, "experimental": e_p},
        "statistically_credible": credible,
        "verdict": verdict,
        "production_change_allowed": False,
        "requires_validation": True,
        "note": NOTHING + " Multiple testing adjustment is reported in results_summary.",
    }


def compare_paired_results(results: list[dict]) -> list[dict]:
    controls: dict[tuple, dict] = {}
    experiments: dict[tuple, dict] = {}
    for row in results:
        design = row.get("design") or {}
        pair = str(design.get("pair_id") or "")
        if not pair:
            continue
        key = (pair, row.get("hypothesis_id") or "",
               row.get("dataset_fingerprint") or "")
        role = design.get("role")
        if role == "control":
            controls.setdefault(key, row)
        elif role == "experimental":
            experiments.setdefault(key, row)
    out = []
    for key in sorted(set(controls) & set(experiments)):
        cmp = compare_runs(controls[key], experiments[key])
        if cmp.get("ok"):
            cmp["pair_id"] = key[0]
            cmp["hypothesis_id"] = key[1]
            out.append(cmp)
    return out


# ── Proposals, challenges and next experiments ──────────────────────────────

def _facts_for(evidence: dict, strategy: str, kinds: tuple[str, ...]) -> list[dict]:
    return [f for f in evidence.get("facts") or []
            if f.get("strategy") == strategy and f.get("kind") in kinds]


def _strategy_weaknesses(evidence: dict, strategy: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for weak in evidence.get("weaknesses") or []:
        if weak.get("strategy") != strategy:
            continue
        cat = str(weak.get("category") or "")
        if cat and cat not in out:
            out[cat] = weak
    return out


def _refs_for(weaknesses: dict[str, dict], categories: tuple[str, ...]) -> list[str]:
    refs: list[str] = []
    for cat in categories:
        weak = weaknesses.get(cat)
        if weak:
            refs.extend(weak.get("evidence_refs") or [])
    return list(dict.fromkeys(refs))


def build_proposals(evidence: dict, results: list[dict],
                    hypotheses: list[dict] | None = None, now=None) -> list[dict]:
    """Advisory, paper-only improvement proposals backed by evidence ids."""
    hyps = hypotheses or []
    out: list[dict] = []
    for strategy in STRATEGIES:
        facts = [f for f in evidence.get("facts") or []
                 if f.get("strategy") == strategy]
        fact_ids = [f["fact_id"] for f in facts]
        weaknesses = _strategy_weaknesses(evidence, strategy)
        runs = [r for r in results if r.get("strategy") == strategy]
        run_ids = [str(r["run_id"]) for r in runs if r.get("run_id")]
        rel_hyps = [h["hypothesis_id"] for h in hyps if h.get("strategy") == strategy]
        draft: list[tuple[str, str, str, str, list[str], list[str]]] = []
        if not facts or any(f["kind"] == "no_paper_snapshot" for f in facts):
            draft.append((
                "collect_paper_evidence",
                f"{strategy}: не менять production; сначала получить read-only paper-снимок",
                "Нет фактического paper-снимка; любые выводы о качестве были бы домыслом.",
                "Запросить read-only snapshot(strategy); не менять лимиты, параметры, бумажные ордера.",
                fact_ids, []))
        sample_refs = _refs_for(weaknesses, ("INSUFFICIENT_SAMPLE", "NO_SAMPLE"))
        if sample_refs:
            draft.append((
                "continue_forward_sample",
                f"{strategy}: продолжать forward paper наблюдение до n>=30",
                "Выборка меньше минимального порога; настройка по шуму запрещена.",
                "Зафиксировать текущие параметры и ждать закрытых paper-сделок; не менять production.",
                sample_refs, run_ids))
        cost_refs = _refs_for(weaknesses, (
            "COST_DEPENDENT", "COST_STRESS", "NEGATIVE_EXPECTANCY",
            "WEAK_PROFIT_FACTOR"))
        if cost_refs:
            draft.append((
                "cost_aware_validation",
                f"{strategy}: не продвигать; проверить издержки и правило входа контролируемым экспериментом",
                "Net-результат отрицателен или не выживает при 2x издержках; "
                "gross-преимущество не доказано.",
                "Поставить парный cost/rule experiment с preregistered control; "
                "требовать измеренные spread/slippage до любого продвижения.",
                cost_refs, run_ids))
        drawdown_refs = _refs_for(weaknesses, ("DRAWDOWN_STREAK",))
        if drawdown_refs:
            draft.append((
                "risk_containment_candidate",
                f"{strategy}: проверить кандидатное ограничение серии убытков/просадки без мартингейла",
                "Наблюдается повышенная просадка или серия убытков; Risk Engine сохраняет финальное вето.",
                "Только research-предложение: throttle/cooldown как отдельная гипотеза; "
                "никакого увеличения лотов после убытков и никаких изменений лимитов без review.",
                drawdown_refs, run_ids))
        attrition_refs = _refs_for(weaknesses, ("SIGNAL_ATTRITION",))
        if attrition_refs:
            draft.append((
                "gate_attrition_review",
                f"{strategy}: разобрать причины rejected/missed/expired сигналов без ослабления гейтов",
                "Высокая доля нереализованных сигналов; причина не установлена.",
                "Read-only разбор причин сигналов и сверка с data provenance; "
                "Risk Engine и quality гейты не ослаблять.",
                attrition_refs, run_ids))
        degradation_refs = _refs_for(weaknesses, ("STRATEGY_DEGRADATION",))
        if degradation_refs:
            draft.append((
                "degradation_governance_review",
                f"{strategy}: деградация обнаружена — открыть advisory governance review, production не менять",
                "Rolling degradation_monitor показывает WARNING/DEGRADED/SUSPENDED; "
                "причина требует review до любых изменений.",
                "Создать governance-запись PROPOSED_NOT_APPLIED с evidence, rollback-конфигом "
                "и validation_required; production не менять; Risk Engine veto без изменений.",
                degradation_refs, run_ids))
        candidate_runs = [r for r in runs if r.get("verdict")
                          == "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"]
        if candidate_runs:
            draft.append((
                "independent_oos_validation",
                f"{strategy}: кандидат paper-only — требуется независимая OOS/forward проверка, не промоушен",
                f"{len(candidate_runs)} прогон(ов) с bootstrap lower>0; это не независимая валидация.",
                "Отдельный хронологический OOS-прогон на сохранённом датасете, Holm-поправка, "
                "cost stress; production не менять до review.",
                fact_ids, [str(r["run_id"]) for r in candidate_runs]))
        if not draft:
            draft.append((
                "no_action_observe",
                f"{strategy}: production не менять; продолжать наблюдение",
                "Нет доказательств, достаточных для изменения стратегии.",
                "Сохранять текущие параметры и paper-only наблюдение.",
                fact_ids, run_ids))
        for kind, title, rationale, change, refs, rids in draft:
            pid = _id("P", {"strategy": strategy, "kind": kind})
            out.append({
                "proposal_id": pid,
                "strategy": strategy,
                "kind": kind,
                "title": title,
                "rationale": rationale,
                "supporting_evidence": list(dict.fromkeys(refs)),
                "supporting_run_ids": list(dict.fromkeys(rids)),
                "related_hypotheses": rel_hyps,
                "proposed_change": change,
                "status": "PROPOSED_NOT_APPLIED",
                "production_change_allowed": False,
                "requires_human_review": True,
                "validation_required": True,
                "created_at": _now(now),
            })
    return out


def challenge_results(results: list[dict]) -> list[dict]:
    """Critical-reviewer pass: deterministic caveats for each finding."""
    out = []
    for row in results:
        caveats: list[str] = []
        n = int(row.get("n") or 0)
        if row.get("verdict") == "DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL":
            caveats.append("diagnostic profile only; no trading signal and no costs")
        else:
            if n < MIN_SAMPLE:
                caveats.append(f"sample n={n} < {MIN_SAMPLE}")
            if row.get("costs_measured") is not True:
                caveats.append("costs are assumptions (measured=false); swap/slippage unmeasured")
            if row.get("split") not in ("oos", "test", "validation"):
                caveats.append(f"split={row.get('split')!r} is not out-of-sample")
            if row.get("verdict") == "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED":
                caveats.append("candidate paper-only edge; requires independent OOS and review")
            if row.get("regime_breakdown_diagnostic_only"):
                caveats.append("regime breakdown is diagnostic and may be confounded")
        caveats.append("multiple-testing family risk; use results_summary Holm-adjusted p-values")
        out.append({
            "run_id": row.get("run_id"),
            "experiment_id": row.get("experiment_id"),
            "strategy": row.get("strategy"),
            "verdict": row.get("verdict"),
            "caveats": caveats,
            "challenged": True,
            "production_change_allowed": False,
            "conclusion": "PAPER_ONLY_RESEARCH_FINDING_NOT_PRODUCTION_APPROVAL",
        })
    return out


def recommend_next_experiments(evidence: dict, hypotheses: list[dict],
                               results: list[dict], *, max_n: int = 3) -> list[dict]:
    hyps = prioritize_tasks(hypotheses)
    out = []
    for hyp in hyps:
        hid = hyp["hypothesis_id"]
        hid_runs = [r for r in results if r.get("hypothesis_id") == hid]
        if any(r.get("verdict") == "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"
               for r in hid_runs):
            reason = "candidate requires independent OOS/replication, not promotion"
        elif hid_runs:
            reason = "prior run was insufficient/negative; next preregistered variant only"
        else:
            reason = "untested hypothesis prioritized by expected information value"
        specs = suggest_experiment_specs(hyp, evidence)
        out.append({
            "recommendation_id": _id("R", {"hypothesis_id": hid, "reason": reason}),
            "hypothesis_id": hid,
            "strategy": hyp["strategy"],
            "research_question": hyp["research_question"],
            "priority_score": hyp.get("priority_score"),
            "reason": reason,
            "suggested_experiment_ids": [s["experiment_id"] for s in specs],
            "status": "RECOMMENDED_NOT_EXECUTED",
            "production_change_allowed": False,
            "note": NOTHING,
        })
        if len(out) >= max_n:
            break
    return out


def suggest_experiment_specs(hypothesis: dict, evidence: dict) -> list[dict]:
    """Concrete offline specs for hypotheses that can run on attributed bars."""
    if hypothesis.get("strategy") != "single_entry":
        # Lot Acceleration paper behavior is researched from its own snapshot and
        # proposals; bar-rule experiments are tagged to single_entry only here.
        return []
    htype = hypothesis.get("hypothesis_type")
    if htype not in ("cost_sensitivity", "entry_rule_robustness",
                     "baseline_experiment", "degradation_review"):
        return []
    symbols = [s for s in hypothesis.get("instruments") or []
               if s in reversal_lab.SPECS]
    if not symbols:
        return []
    symbol = symbols[0]
    hid = hypothesis["hypothesis_id"]
    base = {
        "hypothesis": hypothesis["research_question"],
        "hypothesis_id": hid,
        "strategy": "single_entry",
        "kind": "reversal_payoff",
        "symbol": symbol,
        "split": "dev",
        "seed": 11,
        "n_boot": 200,
        "params": {"rule": "bos5", "tp": 2.0, "sl": 1.0,
                   "horizon": 60, "cost_mult": 1.0, "atr_p": 14},
    }
    if htype == "cost_sensitivity":
        exp_id = f"{hid}-cost2"
        pair = design_experiment_pair(base, "cost_mult", 2.0,
                                      experiment_id=exp_id,
                                      hypothesis_id=hid)
        return [pair["control"], pair["experimental"]] if pair.get("ok") else []
    if htype == "degradation_review":
        # Challenge/retest a degraded rule with the existing evaluator: control
        # runs at the configured cost assumption, experimental doubles only the
        # cost factor. No new signal/backtest engine and no production change.
        exp_id = f"{hid}-retest-cost2"
        pair = design_experiment_pair(base, "cost_mult", 2.0,
                                      experiment_id=exp_id,
                                      hypothesis_id=hid)
        return [pair["control"], pair["experimental"]] if pair.get("ok") else []
    exp_id = f"{hid}-rule"
    pair = design_experiment_pair(base, "rule", "st10x2",
                                  experiment_id=exp_id,
                                  hypothesis_id=hid)
    return [pair["control"], pair["experimental"]] if pair.get("ok") else []


# ── Autonomous learning cycle ───────────────────────────────────────────────

def research_cycle(specs: list[dict], bars_by_symbol: dict,
                   provenance_by_symbol: dict, *,
                   single_snapshot=None, lot_snapshot=None,
                   results_path: Path | None = None,
                   registry_path: Path | None = None,
                   control_path: Path | None = None,
                   now=None, enabled: bool | None = None,
                   max_experiments: int = 3,
                   market_bars: dict | None = None,
                   provenance_market: dict | None = None,
                   n_boot: int = 200) -> dict:
    """One resumable observe→hypothesize→design→run→challenge→recommend cycle."""
    if not lab.auto_research_enabled(enabled):
        return {"ok": True, "status": "disabled", "enabled": False,
                "ran": [], "skipped_duplicate": [], "rejected": [], "deferred": [],
                "errors": [], "budget_usd": 0.0,
                "reason": f"research lab выключен ({lab.LAB_AUTO_ENV}=1 для включения)"}
    if isinstance(max_experiments, bool) or not isinstance(max_experiments, int) \
            or not 1 <= max_experiments <= 20:
        raise ValueError("max_experiments must be integer in [1, 20]")
    control = load_control(control_path)
    if control.get("paused"):
        append_audit("cycle_skipped_paused",
                     {"reason": control.get("reason")}, registry_path, now)
        return {"ok": True, "status": "paused", "enabled": True,
                "ran": [], "skipped_duplicate": [], "rejected": [], "deferred": [],
                "errors": [], "budget_usd": 0.0,
                "reason": control.get("reason") or "research cycle is paused"}
    path = Path(results_path) if results_path is not None else Path(lab.RESULTS_FILE)
    existing_results = lab.load_results(path)
    evidence = analyze_evidence(
        single_snapshot, lot_snapshot,
        market_bars=market_bars, provenance=provenance_market,
        results=existing_results, n_boot=n_boot)
    generated = generate_hypotheses(evidence)
    stored = latest_registry("hypothesis", "hypothesis_id", registry_path)
    stored_by_id = {h["hypothesis_id"]: h for h in stored}
    new_hypotheses = [h for h in generated if h["hypothesis_id"] not in stored_by_id]
    hyp_save = save_hypotheses(new_hypotheses, registry_path, now) if new_hypotheses else {
        "ok": True, "saved": 0, "skipped": 0}
    append_audit("hypotheses_generated",
                 {"tasks": len(evidence["tasks"]), "generated": len(generated),
                  "new_saved": hyp_save["saved"]}, registry_path, now)

    queued_specs = list(specs or [])
    queued_ids = {s.get("experiment_id") for s in queued_specs if isinstance(s, dict)}
    tested_ids = {r.get("hypothesis_id") for r in existing_results
                  if r.get("hypothesis_id")}
    for hyp in prioritize_tasks([*stored, *generated]):
        if hyp["hypothesis_id"] in tested_ids:
            continue
        for spec in suggest_experiment_specs(hyp, evidence):
            if spec["experiment_id"] not in queued_ids:
                queued_specs.append(spec)
                queued_ids.add(spec["experiment_id"])
    selected = queued_specs[:max_experiments]
    over_limit = queued_specs[max_experiments:]

    spec_by_id = {s.get("experiment_id"): s for s in selected if isinstance(s, dict)}
    outcome = lab.autonomous_cycle(selected, bars_by_symbol, provenance_by_symbol,
                                   results_path=path, now=now, enabled=True)
    for rej in outcome.get("rejected") or []:
        spec = spec_by_id.get(rej.get("experiment_id")) or {}
        append_registry({
            "record_type": "rejected_experiment",
            "experiment_id": rej.get("experiment_id"),
            "hypothesis_id": spec.get("hypothesis_id") or "",
            "strategy": spec.get("strategy") or "single_entry",
            "reason": rej.get("reason") or "",
            "spec": spec,
        }, registry_path, now)
    for defer in outcome.get("deferred") or []:
        append_audit("experiment_deferred", defer, registry_path, now)

    results = lab.load_results(path)
    # Mark matching hypotheses as TESTED with run ids (append-only update).
    hyp_updates = []
    by_id = {h["hypothesis_id"]: h for h in [*stored, *generated]}
    for row in results:
        hid = row.get("hypothesis_id")
        if not hid or hid not in by_id:
            continue
        base_hyp = by_id[hid]
        runs = base_hyp.get("experiment_ids") or []
        if row.get("run_id") and row["run_id"] not in runs:
            runs = [*runs, row["run_id"]]
            updated = {**base_hyp, "status": "TESTED", "experiment_ids": runs}
            hyp_updates.append(updated)
            by_id[hid] = updated
    if hyp_updates:
        save_hypotheses(hyp_updates, registry_path, now)

    challenges = challenge_results(results)
    hypotheses_now = list({h["hypothesis_id"]: h for h in [
        *latest_registry("hypothesis", "hypothesis_id", registry_path)]}.values())
    proposals = build_proposals(evidence, results, hypotheses_now, now=now)
    proposal_save = save_proposals(proposals, registry_path, now)
    seen_degradation = {
        str((row.get("payload") or {}).get("proposal_id") or ""):
        ((row.get("payload") or {}).get("state"),
         tuple((row.get("payload") or {}).get("reasons") or []),
         tuple((row.get("payload") or {}).get("flags") or []))
        for row in load_registry("audit", registry_path)
        if row.get("event") == "degradation_governance_task"}
    for prop in proposals:
        if prop.get("kind") != "degradation_governance_review":
            continue
        deg = (evidence.get("accounts", {}).get(prop["strategy"]) or {}).get(
            "degradation") or {}
        key = (deg.get("state"), tuple(deg.get("reasons") or []),
               tuple(deg.get("flags") or []))
        if seen_degradation.get(prop["proposal_id"]) == key:
            continue
        append_audit("degradation_governance_task", {
            "strategy": prop["strategy"],
            "state": deg.get("state"),
            "reasons": list(deg.get("reasons") or []),
            "flags": list(deg.get("flags") or []),
            "proposal_id": prop["proposal_id"],
            "status": "PROPOSED_NOT_APPLIED",
            "production_change_allowed": False,
            "requires_human_review": True,
        }, registry_path, now)
    recommendations = recommend_next_experiments(evidence, hypotheses_now, results)
    rec_save = save_recommendations(recommendations, registry_path, now)
    comparisons = compare_paired_results(results)
    summary = lab.results_summary(results)
    triggers = detect_research_triggers(single_snapshot, lot_snapshot, results)
    append_audit("cycle_completed", {
        "ran": len(outcome.get("ran") or []),
        "skipped_duplicate": len(outcome.get("skipped_duplicate") or []),
        "rejected": len(outcome.get("rejected") or []),
        "deferred": len(outcome.get("deferred") or []),
        "over_limit": len(over_limit),
        "triggers": len(triggers),
        "budget_usd": 0.0,
    }, registry_path, now)
    return {
        **outcome,
        "ok": bool(outcome.get("ok")),
        "status": ("completed_with_errors" if outcome.get("errors")
                   else outcome.get("status", "completed")),
        "selected_specs": [s.get("experiment_id") for s in selected
                           if isinstance(s, dict)],
        "deferred_over_limit": [
            {"experiment_id": s.get("experiment_id"), "reason": "cycle_experiment_limit"}
            for s in over_limit if isinstance(s, dict)],
        "evidence": evidence,
        "hypotheses": hypotheses_now,
        "tasks": evidence["tasks"],
        "challenges": challenges,
        "proposals": proposals,
        "proposal_save": proposal_save,
        "recommendations": recommendations,
        "recommendation_save": rec_save,
        "comparisons": comparisons,
        "triggers": triggers,
        "results_summary": summary,
        "research_only": True,
        "production_change_allowed": False,
        "budget_usd": 0.0,
        "note": NOTHING,
    }


# ── Read-only research interface snapshot ───────────────────────────────────

def detect_research_triggers(single_snapshot=None, lot_snapshot=None,
                             results: list[dict] | None = None) -> list[dict]:
    """Event triggers: significant degradation or inconclusive recent runs."""
    from liquidity_desk.trading import strategy_research as sres
    triggers: list[dict] = []
    for strategy, snap in (("single_entry", single_snapshot),
                           ("lot_acceleration", lot_snapshot)):
        deg = sres.degradation_monitor(snap)
        if deg["state"] not in ("HEALTHY",):
            triggers.append({
                "trigger_id": _id("E", {"s": strategy, "d": deg["state"]}),
                "strategy": strategy, "event": f"degradation:{deg['state']}",
                "severity": ("high" if deg["state"] in ("DEGRADED", "SUSPENDED")
                             else "medium"),
                "details": deg.get("reasons") or deg.get("flags") or [],
                "source": "degradation_monitor",
            })
    for row in results or []:
        if row.get("verdict") in ("NO_TRADES", "INSUFFICIENT_SAMPLE"):
            triggers.append({
                "trigger_id": _id("E", {"run": row.get("run_id"),
                                       "v": row.get("verdict")}),
                "strategy": row.get("strategy") or "single_entry",
                "event": "inconclusive_experiment",
                "severity": "low",
                "details": [str(row.get("experiment_id") or ""),
                            str(row.get("verdict") or "")],
                "source": "research_results",
            })
    return triggers


def build_report(data: dict) -> dict:
    """Deterministic structured report from an overview payload (no AI facts)."""
    summary = data.get("summary") or {}
    tasks = data.get("tasks") or []
    hyps = data.get("hypotheses") or []
    results = data.get("experiments") or []
    proposals = data.get("proposals") or []
    recs = data.get("recommendations") or []
    failed = data.get("failed_experiments") or []
    rejected = data.get("rejected_experiments") or []
    degradation = {}
    for strategy, info in ((data.get("evidence") or {}).get("accounts") or {}).items():
        if isinstance(info, dict):
            deg = info.get("degradation") or {}
            if deg.get("state"):
                degradation[strategy] = deg["state"]
    sections = {
        "overview": data.get("overview") or {},
        "degradation": degradation,
        "statistics": {
            "runs": summary.get("runs", len(results)),
            "by_verdict": summary.get("by_verdict") or {},
            "by_strategy": summary.get("by_strategy") or {},
            "multiple_testing": summary.get("multiple_testing") or {},
        },
        "open_tasks": [{"task_id": t.get("task_id"), "strategy": t.get("strategy"),
                        "category": t.get("category"),
                        "priority_score": t.get("priority_score")}
                       for t in tasks],
        "hypotheses": [{"hypothesis_id": h.get("hypothesis_id"),
                        "strategy": h.get("strategy"),
                        "status": h.get("status")} for h in hyps],
        "findings": [{"run_id": r.get("run_id"),
                      "experiment_id": r.get("experiment_id"),
                      "strategy": r.get("strategy"), "verdict": r.get("verdict"),
                      "n": r.get("n"),
                      "exp": (r.get("metrics") or {}).get(
                          "exp_atr",
                          (r.get("metrics") or {}).get("mean_atr"))}
                     for r in results],
        "comparisons": data.get("comparisons") or [],
        "challenges": data.get("challenges") or [],
        "failed_experiments": [{"run_id": r.get("run_id"),
                                "experiment_id": r.get("experiment_id"),
                                "verdict": r.get("verdict")} for r in failed],
        "rejected_experiments": [{"experiment_id": r.get("experiment_id"),
                                  "reason": r.get("reason")} for r in rejected],
        "proposals": [{"proposal_id": p.get("proposal_id"),
                       "strategy": p.get("strategy"), "kind": p.get("kind"),
                       "title": p.get("title"),
                       "production_change_allowed": False}
                      for p in proposals],
        "recommendations": [{"recommendation_id": r.get("recommendation_id"),
                             "hypothesis_id": r.get("hypothesis_id"),
                             "reason": r.get("reason")} for r in recs],
        "limitations": data.get("limitations") or [],
    }
    markdown = (
        "# Research Lab Report (paper-only, budget $0)\n\n"
        f"- Runs: {sections['statistics']['runs']}\n"
        f"- Open tasks: {len(tasks)}; hypotheses: {len(hyps)}\n"
        f"- Proposals (not applied): {len(proposals)}; "
        f"recommendations: {len(recs)}\n"
        f"- Failed/inconclusive runs preserved: {len(failed)}; "
        f"rejected before run: {len(rejected)}\n"
        f"- Degradation states: {degradation or 'нет данных'}\n"
        f"- Production-approved strategies: 0\n")
    return {"report_id": "research-report-v1", "paper_only": True,
            "budget_usd": 0.0, "production_change_allowed": False,
            "sections": sections, "markdown": markdown,
            "note": NOTHING}


def build_overview(single_snapshot=None, lot_snapshot=None, *,
                   results_path: Path | None = None,
                   registry_path: Path | None = None,
                   control_path: Path | None = None,
                   market_bars: dict | None = None,
                   provenance_market: dict | None = None,
                   n_boot: int = 300) -> dict:
    """Assemble the Research Overview for API/UI; no mutations or execution."""
    path = Path(results_path) if results_path is not None else Path(lab.RESULTS_FILE)
    results = lab.load_results(path)
    summary = lab.results_summary(results)
    evidence = analyze_evidence(
        single_snapshot, lot_snapshot, market_bars=market_bars,
        provenance=provenance_market, results=results, n_boot=n_boot)
    generated = generate_hypotheses(evidence)
    stored_hyp = latest_registry("hypothesis", "hypothesis_id", registry_path)
    merged_hyp = {h["hypothesis_id"]: {**h, "source": "stored"} for h in stored_hyp}
    for hyp in generated:
        if hyp["hypothesis_id"] not in merged_hyp:
            merged_hyp[hyp["hypothesis_id"]] = {**hyp, "source": "generated_live"}
    hypotheses = prioritize_tasks(list(merged_hyp.values()))
    stored_props = latest_registry("proposal", "proposal_id", registry_path)
    proposals = stored_props or build_proposals(evidence, results, hypotheses)
    stored_recs = latest_registry("recommendation", "recommendation_id", registry_path)
    recommendations = stored_recs or recommend_next_experiments(
        evidence, hypotheses, results)
    rejected = load_registry("rejected_experiment", registry_path)
    audit = load_registry("audit", registry_path)
    challenges = challenge_results(results)
    comparisons = compare_paired_results(results)
    failed = [r for r in results if r.get("verdict") not in (
        "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED",
        "DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL")]
    control = load_control(control_path)
    triggers = detect_research_triggers(single_snapshot, lot_snapshot, results)
    data = {
        "version": ORCH_VERSION,
        "paper_only": True,
        "budget_usd": 0.0,
        "production_change_allowed": False,
        "note": NOTHING,
        "control": control,
        "triggers": triggers,
        "roles": {
            "market_analyst": "evidence.regimes (attributed bars only)",
            "strategy_researcher": "tasks + hypotheses",
            "quant_analyst": "summary.multiple_testing + experiment metrics",
            "risk_analyst": "evidence.accounts + proposals (risk_containment)",
            "data_analyst": "evidence.facts (fail-closed provenance checks)",
            "critical_reviewer": "challenges",
            "research_coordinator": "proposals + recommendations + this report",
            "note": ("детерминированные role-views, не AI-консенсус и не "
                     "статистическая валидация"),
        },
        "summary": summary,
        "overview": {
            "runs": len(results),
            "open_tasks": len(evidence["tasks"]),
            "hypotheses": len(hypotheses),
            "failed_experiments": len(failed),
            "rejected_experiments": len(rejected),
            "proposals": len(proposals),
            "recommendations": len(recommendations),
            "paused": bool(control.get("paused")),
        },
        "evidence": evidence,
        "tasks": evidence["tasks"],
        "hypotheses": hypotheses,
        "experiments": results,
        "comparisons": comparisons,
        "challenges": challenges,
        "failed_experiments": failed,
        "rejected_experiments": rejected,
        "proposals": proposals,
        "recommendations": recommendations,
        "history": results,
        "audit": audit,
        "limitations": [
            "Нет сетевого сбора данных: бары и атрибуция подаются вызывающей стороной.",
            "Издержки оценочные (measured=false), swap/slippage не измерены.",
            "Лаб не меняет production-стратегии, лимиты риска и paper_state.",
            "OOS/forward валидация не заменяется результатом одного прогона.",
            "Планировщик по расписанию не включён; запуск только явный (CLI/API opt-in).",
        ],
    }
    data["reports"] = [build_report(data)]
    return data
