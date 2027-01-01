// Tests for the «Гипотезы» screen (#/hypotheses): pure helpers, SVG charts,
// list/detail/empty/loading/error/promote states on contract fixtures, and
// app routing/promote flow with a DOM stub. No browser required.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = [
  path.join(ROOT, "web", "desk", "js", "core.js"),
  path.join(ROOT, "web", "desk", "js", "ui.js"),
  path.join(ROOT, "web", "desk", "js", "views-hypotheses.js")
];
const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout };
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const file of JS) {
  vm.runInContext(readFileSync(file, "utf8"), sandbox, { filename: path.basename(file) });
}
const LD = sandbox.LD;
const H = LD.views.hypotheses;
const clone = (v) => JSON.parse(JSON.stringify(v));

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const noHonesty = (html, label) => chk(!/честн/i.test(html), "word «честность» in " + label);
const count = (html, needle) => (html.match(new RegExp(needle, "g")) || []).length;

const equity = (n, step = 0.1) => Array.from({ length: n }, (_, i) => ({
  t: "2026-01-" + String((i % 28) + 1).padStart(2, "0") + "T00:00:00Z",
  r: Number((i * step).toFixed(3))
}));
const trades = (n) => Array.from({ length: n }, (_, i) => ({
  symbol: i % 2 ? "BTCUSD" : "EURUSD",
  side: i % 2 ? "short" : "long",
  entry_time: "2026-01-01T10:00:00Z",
  gross_r: 0.4,
  net_r: Number((0.1 * (i % 5) - 0.1).toFixed(3)),
  cost_r: 0.04,
  exit_reason: ["timeout", "tp", "sl"][i % 3]
}));

function makeItem(id, status, opts = {}) {
  return {
    id,
    title: "Гипотеза " + id,
    family: opts.family || "breakout",
    horizon: opts.horizon || "swing",
    tf: opts.tf || "4h",
    status,
    promoted_to_forward: opts.promoted === true,
    metrics: {
      n: 120,
      n_oos: 36,
      hit_rate: 0.41,
      avg_r_gross: 0.08,
      avg_r_net: "avg" in opts ? opts.avg : 0.04,
      avg_r_net_oos: 0.03,
      ci_low: 0.01,
      total_r_net: 4.8,
      max_dd_r: -2.1,
      cost_r_avg: 0.04,
      per_symbol: {
        EURUSD: { n: 20, avg_r_net: 0.12, total_r_net: 2.4, hit_rate: 0.45 },
        BTCUSD: { n: 18, avg_r_net: -0.05, total_r_net: -0.9, hit_rate: 0.33 }
      },
      per_year: {
        "2025": { n: 60, avg_r_net: 0.06, total_r_net: 3.6 },
        "2026": { n: 60, avg_r_net: 0.02, total_r_net: 1.2 }
      },
      equity: equity(opts.equityN || 30)
    },
    gates: Object.assign({
      fdr_q: 0.031,
      dsr: 0.97,
      pbo: 0.31,
      ci_positive: true,
      symbols_positive: 7,
      years_positive: 2
    }, opts.gates || {}),
    equity: equity(opts.equityN || 30)
  };
}

const candidate = makeItem("h4_donchian20_swing", "candidate", { avg: 0.04, equityN: 80 });
const rejected = makeItem("h1_ema_pullback", "rejected", { horizon: "intraday", tf: "1h", family: "pullback", avg: -0.06, equityN: 20 });
const insufficient = makeItem("m15_vwap_reclaim", "insufficient", { horizon: "intraday", tf: "15m", family: "vwap", avg: null, equityN: 0 });
const promoted = makeItem("d1_momentum3", "promoted", { promoted: true, tf: "1d", family: "momentum", avg: 0.02, equityN: 50 });
const list = [candidate, rejected, insufficient, promoted];

const multipleTesting = { n_tested: 24, fdr_q: 0.05, note: "BH-FDR по 24 гипотезам реестра." };
const baseState = () => ({
  loading: false,
  error: null,
  hypotheses: clone(list),
  counts: { total: 4, candidate: 1, rejected: 1, insufficient: 1, promoted: 1 },
  multiple_testing: clone(multipleTesting),
  updated_at_utc: "2027-01-01T12:00:00Z",
  note: null,
  filters: H.defaultFilters(),
  sort: { key: "default", dir: "asc" },
  selectedId: "",
  detail: null,
  detailLoading: false,
  detailError: null,
  promotingId: null,
  promoteError: null,
  promoteOk: null
});

function candidateDetail() {
  const d = clone(candidate);
  d.definition = {
    id: d.id,
    title: d.title,
    family: "breakout",
    horizon: "swing",
    tf: "4h",
    symbols: ["ALL"],
    direction: "long",
    entry: { type: "donchian_breakout", lookback: 20 },
    stop: { type: "atr_multiple", k: 2.0, atr_period: 14 },
    target: { type: "r_multiple", r: 2.0 },
    hold_bars: 30,
    execution: "market",
    filters: { session: null, trend: "with" },
    notes: "Проверяем пробой канала Дончиана.",
    registered_at: "2027-01-01"
  };
  d.per_symbol = clone(d.metrics.per_symbol);
  d.per_year = clone(d.metrics.per_year);
  d.equity = equity(120);
  d.trades = trades(60);
  d.forward_paper = null;
  return d;
}
function promotedDetail() {
  const d = candidateDetail();
  d.id = promoted.id;
  d.title = promoted.title;
  d.status = "promoted";
  d.promoted_to_forward = true;
  d.forward_paper = { promoted: true, n_open: 1, n_closed: 2, avg_r_net: 0.15, promoted_at_utc: "2027-01-01T12:05:00Z" };
  return d;
}

// ---------- helpers: statuses, filters, sort, counts ----------
chk(H.effectiveStatus(candidate) === "candidate", "status candidate");
chk(H.effectiveStatus(rejected) === "rejected", "status rejected");
chk(H.effectiveStatus(insufficient) === "insufficient", "status insufficient");
chk(H.effectiveStatus(promoted) === "promoted", "status promoted");
chk(H.effectiveStatus({ status: "candidate", promoted_to_forward: true }) === "promoted", "promoted flag wins over candidate");
chk(H.statusMeta(candidate).label === "кандидат" && H.statusMeta(promoted).label === "в форварде", "status labels");
chk(H.horizonLabel("intraday") === "интрадей" && H.horizonLabel("swing") === "свинг", "horizon labels");
chk(H.defaultFilters().status === "all" && H.defaultFilters().horizon === "all" && H.defaultFilters().tf === "all", "defaultFilters");
chk(H.filterHypotheses(list, { status: "candidate", horizon: "all", tf: "all" }).map((h) => h.id).join() === "h4_donchian20_swing", "filter status candidate");
chk(H.filterHypotheses(list, { status: "all", horizon: "intraday", tf: "all" }).map((h) => h.id).join() === "h1_ema_pullback,m15_vwap_reclaim", "filter horizon intraday");
chk(H.filterHypotheses(list, { status: "all", horizon: "all", tf: "1d" }).map((h) => h.id).join() === "d1_momentum3", "filter tf 1d");
chk(H.filterHypotheses(list, { status: "promoted", horizon: "swing", tf: "4h" }).length === 0, "combined filter empty");
const sortedAvgDesc = H.sortHypotheses(list, { key: "avg_r_net", dir: "desc" });
chk(sortedAvgDesc.map((h) => h.id).join() === "h4_donchian20_swing,d1_momentum3,h1_ema_pullback,m15_vwap_reclaim", "sort avg_r_net desc puts nulls last: " + sortedAvgDesc.map((h) => h.id).join());
const sortedAvgAsc = H.sortHypotheses(list, { key: "avg_r_net", dir: "asc" });
chk(sortedAvgAsc.map((h) => h.id).join() === "h1_ema_pullback,d1_momentum3,h4_donchian20_swing,m15_vwap_reclaim", "sort avg_r_net asc puts nulls last: " + sortedAvgAsc.map((h) => h.id).join());
const sortedStatus = H.sortHypotheses(list, { key: "status", dir: "asc" });
chk(sortedStatus.map((h) => H.effectiveStatus(h)).join() === "candidate,promoted,insufficient,rejected", "sort status order: " + sortedStatus.map((h) => h.id).join());
chk(H.sortHypotheses(list, { key: "default", dir: "asc" }).map((h) => h.id).join() === list.map((h) => h.id).join(), "default sort keeps registry order");
const counts = H.computeCounts(list);
chk(counts.total === 4 && counts.candidate === 1 && counts.promoted === 1 && counts.rejected === 1 && counts.insufficient === 1, "computeCounts: " + JSON.stringify(counts));
chk(H.computeCounts([{ id: "x", status: "candidate", promoted_to_forward: true }]).promoted === 1, "computeCounts counts promoted flag");

// ---------- SVG charts ----------
chk(H.sparkline([]).includes("hyp-spark-empty"), "sparkline empty");
chk(H.sparkline(null).includes("hyp-spark-empty"), "sparkline null");
const onePoint = H.sparkline([{ t: "2027-01-01T00:00:00Z", r: 1.2 }]);
chk(onePoint.includes("<svg") && onePoint.includes("<circle") && onePoint.includes("+1.20R"), "sparkline single point");
const spark = H.sparkline([{ t: "a", r: 0.5 }, { t: "b", r: -0.4 }, { t: "c", r: 1.1 }]);
chk(spark.includes("<polyline") && spark.includes("<line") && spark.includes("var(--good)"), "sparkline polyline + zero + positive color");
noJunk(spark, "sparkline");
const negSpark = H.sparkline([{ t: "a", r: -0.5 }, { t: "b", r: -1.2 }]);
chk(negSpark.includes("var(--short)"), "sparkline negative color");
chk(H.equityChart([]).includes("Кривая equity появится"), "equityChart empty");
const eq = H.equityChart(equity(10));
chk(eq.includes("<svg") && eq.includes("<polyline") && eq.includes("итог"), "equityChart renders svg");
noJunk(eq, "equityChart");
chk(H.equityChart([{ t: "x", r: 0 }]).includes("<svg"), "equityChart single point");

// ---------- list render ----------
{
  const html = H.render(baseState());
  noJunk(html, "list");
  noHonesty(html, "list");
  chk(html.includes("<h1 class=\"ld-h1\">Гипотезы</h1>"), "list: page title");
  chk(html.includes('id="hypCounters"'), "list: counters block");
  for (const label of ["Всего", "Кандидаты", "В форварде", "Отклонено", "Недостаточно данных"]) {
    chk(html.includes(label), "list: counter label " + label);
  }
  chk(html.includes("Проверено 24 гипотез; поправка BH-FDR q=0.05; кандидат — только прошедшая все гейты"), "list: multiple testing banner text");
  chk(html.includes("BH-FDR по 24 гипотезам реестра."), "list: multiple testing note");
  chk(html.includes('id="hypList"') && html.includes("ld-table hyp-table"), "list: table panel");
  chk(html.includes('data-hyp-id="h4_donchian20_swing"') && html.includes('data-hyp-id="h1_ema_pullback"'), "list: rows");
  chk(html.includes('data-action="hyp-select" data-id="h4_donchian20_swing"'), "list: select action");
  chk(html.includes("кандидат") && html.includes("отклонено") && html.includes("недостаточно данных") && html.includes("в форварде"), "list: status badges");
  chk(html.includes("+0.04R") && html.includes("+0.03R") && html.includes("+0.01R"), "list: avg_r_net / OOS / CI");
  chk(html.includes("n=36"), "list: OOS n");
  chk(html.includes("hyp-spark") && html.includes("<polyline"), "list: equity sparkline svg");
  chk(html.includes('data-action="hyp-filter" data-filter-kind="status"') && html.includes('data-filter-value="candidate"'), "list: status filter chips");
  chk(html.includes('data-filter-kind="horizon"') && html.includes("интрадей") && html.includes("свинг"), "list: horizon chips");
  chk(html.includes('data-filter-kind="tf"') && html.includes('data-filter-value="4h"') && html.includes('data-filter-value="1d"'), "list: tf chips");
  chk(html.includes('data-action="hyp-sort" data-sort="avg_r_net"') && html.includes('data-action="hyp-sort" data-sort="status"'), "list: sort controls");
  chk(html.includes("4 из 4"), "list: aside counter");
  chk(html.includes("Выберите гипотезу в таблице"), "list: detail placeholder when nothing selected");
  chk(html.includes("Реестр обновлён 01.01 15:00 MSK"), "list: updated_at in MSK");
}
{
  const st = baseState();
  st.filters = { status: "candidate", horizon: "all", tf: "all" };
  const html = H.render(st);
  noJunk(html, "list filtered");
  chk(html.includes("1 из 4") && html.includes('data-hyp-id="h4_donchian20_swing"') && !html.includes('data-hyp-id="h1_ema_pullback"'), "list: status filter narrows table");
  const empty = H.render(Object.assign(baseState(), { filters: { status: "rejected", horizon: "intraday", tf: "15m" } }));
  chk(empty.includes("По выбранному фильтру гипотез нет.") && empty.includes("hyp-reset-filters"), "list: empty filtered state");
  noJunk(empty, "list empty filter");
}

// ---------- detail render (candidate) ----------
{
  const st = baseState();
  st.selectedId = candidate.id;
  st.detail = candidateDetail();
  const html = H.render(st);
  noJunk(html, "detail candidate");
  noHonesty(html, "detail candidate");
  chk(html.includes('id="hypDetail"') && html.includes("Гипотеза h4_donchian20_swing"), "detail: title");
  chk(html.includes("Определение гипотезы") && html.includes("donchian_breakout · lookback=20"), "detail: definition entry");
  chk(html.includes("atr_multiple · k=2 · atr_period=14") && html.includes("r_multiple · r=2"), "detail: stop/target primitives");
  chk(html.includes("все инструменты") && html.includes("только лонг") && html.includes("30 бар.") && html.includes("маркет"), "detail: symbols/direction/hold/execution");
  chk(html.includes("trend: with") && html.includes("Проверяем пробой канала Дончиана."), "detail: filters/notes");
  chk(html.includes("Чек-лист гейтов") && html.includes('id="hypGates"'), "detail: gates block");
  for (const g of ["FDR q ≤ 0.05", "DSR ≥ 0.95", "PBO &lt; 0.5", "Нижняя граница 95% CI &gt; 0", "Положительных символов ≥ 6 из 10", "Положительных лет ≥ 50%"]) {
    chk(html.includes(g), "detail: gate label " + g);
  }
  chk(html.includes("q=0.031") && html.includes("0.970") && html.includes("0.310") && html.includes("7/10") && html.includes("2/2"), "detail: gate values");
  chk(count(html, "hyp-gate is-pass") === 6, "detail: all 6 gates pass: " + count(html, "hyp-gate is-pass"));
  chk(html.includes("Метрики train / OOS") && html.includes("Train (вся выборка)") && html.includes("OOS (хвост 30%)"), "detail: train/OOS cards");
  chk(html.includes("+0.04R") && html.includes("+0.03R") && html.includes("+0.08R") && html.includes("41%"), "detail: metric values");
  chk(html.includes("120") && html.includes("36") && html.includes("+4.80R") && html.includes("−2.10R"), "detail: n/oos/total/maxdd");
  chk(html.includes("hyp-equity-svg") && html.includes("<polyline"), "detail: equity chart");
  chk(html.includes("Вклад по символам") && html.includes("EUR/USD") && html.includes("BTC/USDT") && html.includes("+0.12R") && html.includes("−0.05R"), "detail: per_symbol table");
  chk(html.includes("Вклад по годам") && html.includes("2025") && html.includes("2026") && html.includes("+0.06R"), "detail: per_year table");
  chk(html.includes("Последние сделки") && html.includes("hyp-trades-table") && html.includes("таймаут") && html.includes("цель") && html.includes("стоп"), "detail: trades table");
  chk(count(html, "<tr><td class=\"mono\">") === 50, "detail: trades capped at 50: " + count(html, "<tr><td class=\"mono\">"));
  chk(html.includes('data-action="hyp-promote" data-id="h4_donchian20_swing"') && html.includes("В форвард (paper)"), "detail: promote button for candidate");
  chk(!html.includes('id="hypForward"') && !html.includes("Форвард (paper)"), "detail: no forward block when not promoted");
  chk(html.includes('class="hyp-row is-selected" data-hyp-id="h4_donchian20_swing"'), "detail: selected row highlighted");
}
// gates fail / unknown
{
  const st = baseState();
  st.selectedId = candidate.id;
  const d = candidateDetail();
  d.gates = { fdr_q: 0.2, dsr: 0.5, pbo: 0.8, ci_positive: false, symbols_positive: 3, years_positive: 0.4 };
  d.metrics.ci_low = -0.02;
  st.detail = d;
  const html = H.render(st);
  noJunk(html, "detail gates fail");
  chk(count(html, "hyp-gate is-fail") === 6, "detail: all gates fail: " + count(html, "hyp-gate is-fail"));
  chk(html.includes("не пройден") && html.includes("3/10") && html.includes("40%"), "detail: fail values");
  const d2 = candidateDetail();
  d2.gates = {};
  st.detail = d2;
  const html2 = H.render(st);
  noJunk(html2, "detail gates unknown");
  chk(count(html2, "hyp-gate is-unknown") === 6, "detail: missing gates → unknown: " + count(html2, "hyp-gate is-unknown"));
  chk(html2.includes("нет данных"), "detail: unknown gate word");
}
// promoted detail + forward paper
{
  const st = baseState();
  st.selectedId = promoted.id;
  st.detail = promotedDetail();
  const html = H.render(st);
  noJunk(html, "detail promoted");
  noHonesty(html, "detail promoted");
  chk(html.includes('id="hypForward"') && html.includes("Форвард (paper)"), "promoted: forward block");
  chk(html.includes("в форварде") && html.includes("с 01.01 15:05 MSK"), "promoted: status + since");
  chk(html.includes("Открыто") && html.includes("Закрыто") && html.includes("+0.15R"), "promoted: forward counters");
  chk(html.includes("не служит доказательством края"), "promoted: forward caveat");
  chk(!html.includes('data-action="hyp-promote"'), "promoted: no promote button");
}
// promote loading / error / success
{
  const st = baseState();
  st.selectedId = candidate.id;
  st.detail = candidateDetail();
  st.promotingId = candidate.id;
  const busy = H.render(st);
  noJunk(busy, "promote busy");
  chk(busy.includes('data-action="hyp-promote" data-id="h4_donchian20_swing" disabled') && busy.includes("Отправляю…"), "promote: busy button disabled");
  const st2 = baseState();
  st2.selectedId = candidate.id;
  st2.detail = candidateDetail();
  st2.promoteError = { message: "Гипотеза уже продвинута в форвард (paper)", status: 409, id: candidate.id };
  const err = H.render(st2);
  noJunk(err, "promote error");
  chk(err.includes("Не удалось продвинуть в форвард: Гипотеза уже продвинута в форвард (paper)"), "promote: error banner");
  const st3 = baseState();
  st3.selectedId = candidate.id;
  st3.detail = candidateDetail();
  st3.promoteOk = { id: candidate.id, forward: { promoted: true, n_open: 1, n_closed: 0, avg_r_net: null } };
  const ok = H.render(st3);
  noJunk(ok, "promote ok");
  chk(ok.includes("Гипотеза продвинута в форвард (paper)."), "promote: success banner");
}

// ---------- empty / loading / error states ----------
{
  const empty = H.render({
    loading: false, error: null, hypotheses: [],
    counts: { total: 0, candidate: 0, rejected: 0, insufficient: 0, promoted: 0 },
    multiple_testing: { n_tested: 0, fdr_q: 0.05, note: "Реестр ещё не считался." }
  });
  noJunk(empty, "empty state");
  noHonesty(empty, "empty state");
  chk(empty.includes("Реестр гипотез ещё не считался — запусти python -m liquidity_desk.desk.hypotheses run"), "empty: exact command text");
  chk(empty.includes('id="hypEmpty"') && empty.includes("Проверено 0 гипотез; поправка BH-FDR q=0.05; кандидат — только прошедшая все гейты"), "empty: banner + empty panel");
  chk(!empty.includes("hypList"), "empty: no table");
  const loading = H.render({ loading: true });
  noJunk(loading, "loading");
  chk(loading.includes("Загружаю реестр гипотез…") && loading.includes("ld-skeleton") && loading.includes("Гипотезы"), "loading: skeleton state");
  const err = H.render({ loading: false, error: { message: "Хранилище гипотез повреждено: невалидный JSON" }, hypotheses: [] });
  noJunk(err, "error state");
  chk(err.includes("Не удалось получить реестр гипотез") && err.includes("Повторить") && err.includes("невалидный JSON"), "error: error block with retry");
  const staleErr = H.render(Object.assign(baseState(), { error: { message: "таймаут 10 с" } }));
  noJunk(staleErr, "partial error");
  chk(staleErr.includes("Показаны последние загруженные данные: таймаут 10 с") && staleErr.includes("hyp-table"), "error: cached data kept with warning");
  const dloading = H.render(Object.assign(baseState(), { selectedId: candidate.id, detailLoading: true }));
  noJunk(dloading, "detail loading");
  chk(dloading.includes("Загружаю гипотезу…") && dloading.includes("ld-skeleton"), "detail loading: skeleton");
  const derr = H.render(Object.assign(baseState(), { selectedId: candidate.id, detailError: { message: "Гипотеза не найдена" } }));
  noJunk(derr, "detail error");
  chk(derr.includes("Не удалось загрузить гипотезу") && derr.includes("Гипотеза не найдена") && derr.includes('data-action="hyp-detail-retry"'), "detail error: retry block");
}
// statuses standalone
{
  for (const [item, label] of [[candidate, "кандидат"], [rejected, "отклонено"], [insufficient, "недостаточно данных"], [promoted, "в форварде"]]) {
    const b = H.statusBadge(item);
    chk(b.includes(label) && b.includes("ld-status"), "statusBadge " + label);
    noJunk(b, "statusBadge " + label);
  }
}
// static wiring: index.html + app.js
{
  const indexHtml = readFileSync(path.join(ROOT, "web", "desk", "index.html"), "utf8");
  chk(indexHtml.includes('href="#/hypotheses"') && indexHtml.includes("Гипотезы"), "index.html: hypotheses nav link");
  chk(indexHtml.includes('data-nav-extra="hypotheses"'), "index.html: extra nav attr (keeps 7 data-nav tabs)");
  chk(indexHtml.includes('/js/views-hypotheses.js'), "index.html: loads views-hypotheses.js");
  chk(!/честн/i.test(indexHtml), "index.html: no forbidden word");
  const appJs = readFileSync(path.join(ROOT, "web", "desk", "js", "app.js"), "utf8");
  chk(appJs.includes("parseAppRoute") && appJs.includes('"/hypotheses"') && appJs.includes("loadHypotheses"), "app.js: hypotheses route/loader wiring");
  const css = readFileSync(path.join(ROOT, "web", "desk", "app.css"), "utf8");
  chk(css.includes(".hyp-table") && css.includes(".hyp-gates") && css.includes(".hyp-spark"), "app.css: hypotheses styles");
  chk(!/честн/i.test(css), "app.css: no forbidden word");
}

// ---------- app routing / detail / promote with DOM stub ----------
{
  function makeEl(id) {
    return {
      id, innerHTML: "", textContent: "", className: "", value: "",
      style: {}, dataset: {}, attrs: {}, children: [], parentNode: null,
      classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, toggle() {} },
      setAttribute(k, v) { this.attrs[k] = String(v); },
      getAttribute(k) { return this.attrs[k] != null ? this.attrs[k] : null; },
      hasAttribute(k) { return this.attrs[k] != null; },
      removeAttribute(k) { delete this.attrs[k]; },
      addEventListener() {}, appendChild(c) { this.children.push(c); c.parentNode = this; },
      removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; },
      focus() {}, blur() {}, click() {}, closest() { return null; }, matches() { return false; },
      querySelectorAll() { return []; }, querySelector() { return null; }
    };
  }
  const elements = new Map();
  const handlers = {};
  const document = {
    readyState: "loading", activeElement: null,
    documentElement: makeEl("html"), body: makeEl("body"), title: "",
    getElementById(id) { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); },
    querySelector() { return null; }, querySelectorAll() { return []; },
    createElement(tag) { return makeEl(tag); },
    addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
    dispatch(name, ev) { (handlers[name] || []).forEach((fn) => fn(ev)); }
  };
  const listPayload = {
    schema_version: "hypotheses_v1",
    updated_at_utc: "2027-01-01T12:00:00Z",
    counts: { total: 4, candidate: 1, rejected: 1, insufficient: 1, promoted: 1 },
    multiple_testing: clone(multipleTesting),
    hypotheses: clone(list)
  };
  const detailPayload = candidateDetail();
  const routes = {
    "/api/desk/hypotheses": listPayload,
    "/api/desk/hypotheses/h4_donchian20_swing": detailPayload,
    "/api/desk/hypotheses/h1_ema_pullback": clone(rejected)
  };
  let promoteMode = "fail";
  const calls = [];
  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    calls.push({ url: String(url), method });
    if (method === "POST" && String(url) === "/api/desk/hypotheses/h4_donchian20_swing/promote") {
      if (promoteMode === "fail") {
        return { ok: false, status: 409, json: async () => ({ error: "Продвинуть можно только кандидата", code: "not_candidate" }) };
      }
      return { ok: true, status: 200, json: async () => ({ ok: true, promoted_to_forward: true, forward: { promoted: true, n_open: 1, n_closed: 2, avg_r_net: 0.15 } }) };
    }
    const key = String(url);
    if (routes[key]) return { ok: true, status: 200, json: async () => routes[key] };
    return { ok: false, status: 404, json: async () => ({ error: "нет данных" }) };
  };
  const store = new Map();
  const sb = {
    console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout, AbortController,
    document, fetch: fetchMock, confirm: () => true,
    location: { hash: "#/hypotheses" },
    localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) },
    addEventListener() {}, removeEventListener() {},
    URL: { createObjectURL: () => "blob:x", revokeObjectURL() {} }, Blob: class {}
  };
  sb.window = sb;
  sb.globalThis = sb;
  vm.createContext(sb);
  for (const f of JS.concat([path.join(ROOT, "web", "desk", "js", "app.js")])) {
    vm.runInContext(readFileSync(f, "utf8"), sb, { filename: path.basename(f) });
  }
  const tick = (ms) => new Promise((r) => setTimeout(r, ms || 30));
  const app = sb.LD.app;
  app.init();
  await tick(50);
  const view = () => String(elements.get("view").innerHTML || "");
  chk(calls.some((c) => c.url === "/api/desk/hypotheses"), "app: requests /api/desk/hypotheses on route");
  chk(view().includes("Гипотезы") && view().includes("ld-table hyp-table") && view().includes("h4_donchian20_swing"), "app: list rendered");
  noJunk(view(), "app list view");
  noHonesty(view(), "app list view");
  chk(app.state.route.name === "hypotheses" && app.state.route.params.id === "", "app: route parsed as hypotheses");

  app.handleAction("hyp-select", { getAttribute: (k) => (k === "data-id" ? "h4_donchian20_swing" : null) });
  await tick(50);
  chk(calls.some((c) => c.url === "/api/desk/hypotheses/h4_donchian20_swing"), "app: detail requested on hyp-select");
  chk(view().includes("Определение гипотезы") && view().includes("Чек-лист гейтов") && view().includes("В форвард (paper)"), "app: detail rendered");
  noJunk(view(), "app detail view");
  noHonesty(view(), "app detail view");

  app.handleAction("hyp-filter", { getAttribute: (k) => (k === "data-filter-kind" ? "status" : k === "data-filter-value" ? "candidate" : null) });
  chk(view().includes("1 из 4") && !view().includes('data-hyp-id="h1_ema_pullback"'), "app: hyp-filter narrows list");
  app.handleAction("hyp-reset-filters", { getAttribute: () => null });
  chk(view().includes("4 из 4"), "app: reset filters");

  app.handleAction("hyp-sort", { getAttribute: (k) => (k === "data-sort" ? "avg_r_net" : null) });
  chk(app.state.screens.hypotheses.sort.key === "avg_r_net" && app.state.screens.hypotheses.sort.dir === "desc", "app: hyp-sort avg_r_net desc");
  app.handleAction("hyp-sort", { getAttribute: (k) => (k === "data-sort" ? "avg_r_net" : null) });
  chk(app.state.screens.hypotheses.sort.dir === "asc", "app: hyp-sort toggles dir");

  // promote failure → inline error, state intact
  await app.promoteHypothesis("h4_donchian20_swing");
  await tick(20);
  chk(view().includes("Не удалось продвинуть в форвард: Продвинуть можно только кандидата"), "app: promote 409 shows error message");
  chk(app.state.screens.hypotheses.promotingId === null && app.state.screens.hypotheses.promoteError, "app: promote failure clears busy");
  noJunk(view(), "app promote error view");

  // promote success → list + detail updated, forward block shown
  promoteMode = "ok";
  await app.promoteHypothesis("h4_donchian20_swing");
  await tick(20);
  chk(app.state.screens.hypotheses.promoteOk && app.state.screens.hypotheses.promoteOk.id === "h4_donchian20_swing", "app: promote success recorded");
  chk(view().includes("Гипотеза продвинута в форвард (paper)."), "app: promote success banner");
  chk(view().includes('id="hypForward"') && view().includes("+0.15R"), "app: forward block rendered after promote");
  chk(app.state.screens.hypotheses.detail.promoted_to_forward === true && app.state.screens.hypotheses.detail.status === "promoted", "app: detail marked promoted");
  chk(!view().includes('data-action="hyp-promote"'), "app: promote button gone after success");
  noJunk(view(), "app promote ok view");
  noHonesty(view(), "app promote ok view");

  // deep link #/hypotheses/<id>
  sb.location.hash = "#/hypotheses/h1_ema_pullback";
  app.onRouteChange();
  await tick(60);
  chk(calls.some((c) => c.url === "/api/desk/hypotheses/h1_ema_pullback"), "app: deep link loads detail");
  chk(view().includes("Гипотеза h1_ema_pullback") && view().includes("отклонено"), "app: deep link detail rendered");
  noJunk(view(), "app deep link view");
}

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("HYPOTHESES UI OK (list, detail, gates, empty/loading/error, promote, routing)");
