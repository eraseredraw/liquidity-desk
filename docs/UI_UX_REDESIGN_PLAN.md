# UI / UX REDESIGN PLAN

**Дата:** 2026-12-24  
**Principle:** audit first, redesign second. Preserve shared shell and working
pages; remove duplication only after route/contract preservation. No full visual
rewrite before underlying data flow is correct.

## 1. Current UI inventory

### Pages served

| Route | Page | Role | Status |
|---|---|---|---|
| `/` | `desk_v2.html` | decision-first overview, journal, action/no-action | WORKING |
| `/v2` | same | alias | WORKING |
| `/screen` | `screen.html` | market screener | WORKING |
| `/chart` | `chart.html` | single instrument chart, levels/markers/reviews | WORKING |
| `/zones-map` | zones map | zone map | WORKING |
| `/heat` | heat | correlation/heat | WORKING |
| `/reversals` / `/breakouts` | lab outputs | research pages | WORKING |
| `/pipeline` | pipeline | agents/flow | WORKING |
| `/llm-review` | LLM review | advisory reviews | WORKING |
| `/oracle` | oracle | calibration/postmortem | WORKING |
| `/paper` | `paper.html` | virtual terminal, accounts | WORKING |
| `/strategy` | `strategy.html` | Phase 2 diagnostics | WORKING |
| `/research` | `research.html` | Phase 3 lab | WORKING |
| `/reviews` | postmortems | verdict reviews | WORKING |
| `/faq` | FAQ | help | WORKING |
| `/classic` | `dashboard.html` | legacy dashboard | LEGACY |
| `/tv` | `tradingview.html` | market watch / snapshot page | MISNAMED, no TradingView library |
| `/desk` | `desk.html` | legacy oxide desk | LEGAL |
| `/` legacy | `dashboard.html`, `web/legacy/dashboard.html` | old deep dashboard | legacy |
| `web/index.html` | standalone standalone | duplicated concept | legacy/unused for main UI |

### Shared components

- `tokens.css`, `components.css`, `shell.js`, `strip.js`, `i18n.js`, `mode.js`
  provide navigation, themes, freshness strip, seats, status bar.
- New pages (`research.html`, `strategy.html`, `paper.html`) use shared CSS/shell
  and avoid `:root`.
- Some older pages still have their own layouts and sometimes their own color
  variables.

## 2. Issues

1. **Navigation gaps.** `shell.js` NAV does not include `/strategy` and
   `/research`; they are linked from page headers only.
2. **Misleading `/tv` page.** It is a market watch dashboard, not TradingView
   integration; chart workspace is `/chart`.
3. **Legacy duplicates.** `dashboard.html`, `legacy/dashboard.html`, `desk.html`,
   `index.html`, `/classic` overlap new desk/chart roles.
4. **CDN/vendor duplication.** `index.html`/`dashboard.html` use unpkg
   Lightweight Charts while `/chart` uses local vendor.
5. **High cognitive load on `/`.** Many panels on one page; useful for expert,
   but lacks collapsible/progressive hierarchy.
6. **Data source/freshness is present globally**, but chart-specific provenance
   (provider, fidelity, final bar time) not always visible next to chart.
7. **Paper/research separation is good**, but users need clearer distinction of
   Backtest / Paper / Shadow (once Shadow exists) and advisory vs production.
8. **No unified error/loading/empty states** across all pages.
9. **Accessibility/i18n.** i18n exists, but some legacy pages mix hardcoded text.
10. **Mobile.** responsive on many pages, but expert workspaces are optimized
    for desktop.

## 3. Target terminal architecture

Preferred conceptual structure for Trading Desk:

```
Left column:
  Watchlist / instrument navigation
  Symbol gate + provider/fidelity badge
  Alerts list

Center:
  Main chart with overlays
  Top controls: symbol, timeframe, source, freshness, final bar
  Data quality panel below chart

Right column:
  Current signal / WAIT-NO TRADE
  Risk assessment
  AI advisory (clearly advisory)
  Validation/holdout state

Bottom:
  Paper positions/orders/trade history
  Journal/analytics tabs
```

General rules:

- Resizable/collapsible sections.
- Persistent layout preferences in `localStorage`.
- Loading, empty and error states for every panel.
- Explicit labels: Live / Delayed / Historical / Simulated / Research-only.
- No decorative animations; high information density first.

## 4. Incremental redesign plan

### Step 1 — navigation contract completion (P2, low risk)

- Add `/strategy`, `/research`, `/paper`, `/chart`, `/screen` to NAV.
- Rename visible `/tv` item to Market Watch or redirect `/tv` to `/screen`.
- Keep old routes for compatibility.

### Step 2 — chart provenance (P2)

- In chart header show provider, source symbol, fidelity, final bar timestamp,
  staleness.
- Add chart-side error/empty states.

### Step 3 — paper/research mode clarity (P2)

- Add top badges: `PAPER ONLY`, `BUDGET $0`, `ADVISORY`,
  `PRODUCTION_CHANGE_ALLOWED=false`.
- Clearly distinguish signal / experiment / finding / recommendation.

### Step 4 — chart adapter and overlay API (P2/P3)

- Introduce chart adapter between pages and LightweightCharts.
- Add overlay serializer and overlay IDs (BOS/CHoCH/FVG etc. only when analytically
  defined).
- Add signal deep link (`symbol`, `timeframe`, `timestamp`, `signal_id`).

### Step 5 — panel hierarchy on `/` (P3)

- Collapse non-critical panels by default: calibration, news parser, advanced
  validation.
- Keep decision + journal + validation summary above the fold.

### Step 6 — state consistency (P3)

- Shared UI helper for loading/empty/error states.
- Consistent badge components for OK/WARN/FAIL/UNKNOWN.

### Step 7 — legacy cleanup (P3, after review)

- Mark `dashboard.html`/`index.html`/`desk.html` as legacy with visible banner.
- Remove only after redirect/data contract preservation and owner approval.

## 5. Components to standardize

| Component | Behavior |
|---|---|
| Data badge | provider/source/fidelity/freshness |
| Status badge | OK/WARN/STALE/ERROR/UNKNOWN |
| Risk badge | gate mode, veto reason |
| Signal badge | buy/sell/wait/no-trade/advisory |
| Paper badge | paper-only, budget, no auto-execution |
| Mode badge | Backtest/Paper/Shadow/Research |
| Record link | journal/verdict/signal ID |
| Error state | reason + retry action |
| Empty state | reason, no fabricated data |

## 6. Accessibility and i18n

- Preserve `i18n.js` keys for all new strings.
- Keyboard focus for navigation and interactive panels.
- Color-blind safe palettes: pair color with text/badge, not color alone.
- Avoid decorative animation; allow reduced motion.

## 7. Acceptance criteria

- Every required panel has loading/empty/error state.
- Every chart displays source/finality/freshness.
- Paper/research pages clearly state no order execution and no profitability
  claim.
- No new mandatory paid service/CDN.
- Node render tests and UI shell tests remain green (except known CRLF/LF
  baseline until fixed).
- Existing routes preserved or explicitly redirected.
