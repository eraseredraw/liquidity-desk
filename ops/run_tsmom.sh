#!/usr/bin/env bash
# ops/run_tsmom.sh — one-command TSMOM H1 run: data readiness check -> registry -> random baseline.
# Uses the engine cache (LD_HYP_CACHE_DIR, default var/hyp_cache); offline only.
# Long steps print a heartbeat every 30 s and are killed after LD_TSMOM_TIMEOUT seconds.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PY="${LD_PYTHON:-python3}"
VAR_DIR="${LD_VAR_DIR:-$ROOT/var}"
LOG_DIR="$VAR_DIR/logs"
CACHE_DIR="${LD_HYP_CACHE_DIR:-$VAR_DIR/hyp_cache}"
VARIANTS="${LD_TSMOM_VARIANTS:-200}"
STEP_TIMEOUT="${LD_TSMOM_TIMEOUT:-1800}"
CHECK_ONLY="${LD_TSMOM_CHECK_ONLY:-0}"

mkdir -p "$VAR_DIR" "$LOG_DIR"
export LD_HYP_CACHE_DIR="$CACHE_DIR"
cd "$ROOT"

log() { printf '%s [tsmom] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

log "cache=$CACHE_DIR variants=$VARIANTS timeout=${STEP_TIMEOUT}s"
"$PY" - <<'PYEOF'
import sys
from liquidity_desk.desk import hypotheses as H
from liquidity_desk.desk import hypothesis_data as hd

bad = []
for sym in H.ALL_SYMBOLS:
    meta = hd.load_bars_meta(sym, "1h", allow_network=False)
    bars = meta.get("bars") or []
    span = (bars[-1]["time"] - bars[0]["time"]) / 86400.0 if len(bars) > 1 else 0.0
    print(f"  {sym:<7} n={len(bars):>6} span={span:>6.0f}d "
          f"origin={meta.get('origin')} source={meta.get('source')} error={meta.get('error')}")
    if len(bars) < 2000 or span < 365:
        bad.append(sym)
if bad:
    print(f"DATA NOT READY: {', '.join(bad)} (need all 10 symbols, >=2000 H1 bars, span >=365d)")
    sys.exit(3)
print("DATA READY (all 10 symbols, H1 >= 2000 bars, span >= 365d)")
PYEOF

if [[ "$CHECK_ONLY" == "1" ]]; then
  log "check-only: data ready, not running"
  exit 0
fi

run_step() {
  local name="$1"
  shift
  local log_file="$LOG_DIR/${name}.log"
  local start
  start=$(date +%s)
  "$@" >"$log_file" 2>&1 &
  local pid=$!
  log "$name started pid=$pid log=$log_file"
  while kill -0 "$pid" 2>/dev/null; do
    sleep 30
    if kill -0 "$pid" 2>/dev/null; then
      local now
      now=$(date +%s)
      local elapsed=$((now - start))
      log "$name heartbeat elapsed=${elapsed}s pid=$pid"
      if (( elapsed > STEP_TIMEOUT )); then
        log "$name TIMEOUT after ${elapsed}s, killing pid=$pid"
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        return 124
      fi
    fi
  done
  local rc=0
  wait "$pid" || rc=$?
  local elapsed=$(( $(date +%s) - start ))
  log "$name finished rc=$rc elapsed=${elapsed}s"
  tail -n 25 "$log_file" || true
  return "$rc"
}

run_step "hypotheses" "$PY" -m liquidity_desk.desk.hypotheses run --offline \
  --store "$VAR_DIR/desk_hypotheses.json"
run_step "baseline" "$PY" -m liquidity_desk.desk.baseline run --offline \
  --variants "$VARIANTS" --out "$VAR_DIR/baseline.json"

"$PY" - <<'PYEOF'
import json
from pathlib import Path

var = Path(__import__("os").environ.get("LD_VAR_DIR", "var"))
store = json.loads((var / "desk_hypotheses.json").read_text(encoding="utf-8"))
base = json.loads((var / "baseline.json").read_text(encoding="utf-8"))
bm = {r["hypothesis_id"]: r for r in base.get("hypotheses", [])}
rows = []
for h in store.get("hypotheses", []):
    if not str(h["id"]).startswith("h1_tsmom_"):
        continue
    m = h.get("metrics") or {}
    g = h.get("gates") or {}
    b = bm.get(h["id"]) or {}
    rows.append({
        "id": h["id"], "status": h["status"],
        "n": m.get("n"), "avg_r_net": m.get("avg_r_net"),
        "avg_r_net_recent_tail": m.get("avg_r_net_oos"),
        "q": g.get("fdr_q"), "dsr": g.get("dsr"), "pbo": g.get("pbo"),
        "reasons": h.get("status_reasons") or [],
        "random_mean_r": b.get("random_mean_r"),
        "random_p": b.get("p_value"), "random_share_ge": b.get("share_ge"),
        "edge_r": b.get("edge_r"), "baseline_reason": b.get("reason"),
    })
out = {
    "counts": store.get("counts"),
    "multiple_testing": store.get("multiple_testing"),
    "tsmom": rows,
}
(var / "tsmom_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                        encoding="utf-8")

# keep TRIALS.csv honest: every TSMOM variant is recorded after the first run
import csv
trials_path = Path("docs/audit/TRIALS.csv")
if trials_path.is_file():
    with trials_path.open(encoding="utf-8", newline="") as f:
        trial_rows = list(csv.DictReader(f))
        fields = list(trial_rows[0].keys()) if trial_rows else [
            "id", "date", "hypothesis", "changes", "avg_r_net", "n", "status", "reasons"]
    defs = {}
    for p in sorted(Path("hypotheses").glob("h1_tsmom_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        defs[d["id"]] = d
    by_id = {r["id"]: r for r in trial_rows}
    for r in rows:
        d = defs.get(r["id"], {})
        by_id[r["id"]] = {
            "id": r["id"],
            "date": d.get("registered_at") or "2027-01-02",
            "hypothesis": d.get("title") or r["id"],
            "changes": d.get("notes") or "",
            "avg_r_net": "" if r["avg_r_net"] is None else f"{float(r['avg_r_net']):.4f}",
            "n": int(r["n"] or 0),
            "status": r["status"],
            "reasons": ";".join(r["reasons"] or []),
        }
    ordered = [by_id[k] for k in sorted(by_id)]
    with trials_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(ordered)

print(f"tsmom hypotheses: {len(rows)} -> {var / 'tsmom_summary.json'}")
for r in rows:
    print(f"{r['id']:<24} {r['status']:<12} n={r['n']} avg={r['avg_r_net']} "
          f"rand={r['random_mean_r']} p={r['random_p']}")
PYEOF
log "all done: $VAR_DIR/desk_hypotheses.json, $VAR_DIR/baseline.json, $VAR_DIR/tsmom_summary.json"
