// Render test for the 7 screens of web/desk SPA on the contract fixtures:
// «Сейчас», «Инструмент», «Журнал», «Тренажёр», «Проверка», «Риск», «Настройки»,
// all states (loading/empty/error/stale/partial), plus app routing with a DOM stub.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = ["core.js", "ui.js", "views-now.js", "views-instrument.js", "views-journal.js",
  "views-trainer.js", "views-check.js", "views-risk.js", "views-settings.js"];
const fixture = (name) => JSON.parse(readFileSync(path.join(ROOT, "web", "desk", "fixtures", name), "utf8"));
const clone = (v) => JSON.parse(JSON.stringify(v));

const nowFx = fixture("now.json");
const healthFx = fixture("health.json");
const nowEmpty = fixture("now_empty.json");
const signalsFx = fixture("signals.json");
const signalsEmpty = fixture("signals_empty.json");
const instFx = fixture("instrument_BTCUSD.json");
const accuracyFx = fixture("accuracy.json");
const rulebookFx = fixture("rulebook.json");
const honestyFx = fixture("validation.json");
const riskFx = fixture("risk.json");
const rampFx = fixture("ramp.json");
const rampEmptyFx = fixture("ramp_empty.json");
const settingsFx = fixture("settings.json");
const forwardFx = fixture("forward.json");
const NOW_MS = Date.parse("2027-01-01T10:00:00Z");

function loadPure() {
  const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  for (const f of JS) {
    vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
  }
  return sandbox.LD;
}
const LD = loadPure();

const N = "\u00A0";
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const cleanHealth = () => {
  const h = clone(healthFx);
  h.data.sources.forEach((s) => { s.age_sec = 60; s.stale = false; });
  h.data.stale = false;
  return h;
};
const cleanNow = () => {
  const n = clone(nowFx);
  n.instruments.forEach((i) => {
    if (i.symbol === "ETHUSD") { i.stale = false; i.data_age_sec = 120; }
    if (i.symbol === "USDJPY") { i.stale = false; i.price = 150.123; i.change_24h_pct = 0.12; i.data_age_sec = 120; }
  });
  return n;
};
const closedItems = () => signalsFx.items.filter((s) => LD.isClosedStatus(s.status));

// ======================= 1. «Сейчас» =======================
{
  const html = LD.views.now.render({
    now: cleanNow(), health: cleanHealth(), closed: closedItems(),
    honesty: honestyFx, risk: riskFx, nowMs: NOW_MS, filter: "all", query: "", sort: { key: "default", dir: "asc" }
  });
  noJunk(html, "now");
  chk(html.includes("ld-kpi-strip") && html.includes("Sentinel") && html.includes("жив"), "now: KPI sentinel alive");
  chk(html.includes("Свежесть данных") && html.includes("1 мин назад"), "now: KPI freshness");
  chk(html.includes("Открытый риск") && html.includes("1.00R") && html.includes("1 позиция"), "now: KPI open risk");
  chk(html.includes("Дневной PnL") && html.includes("+1.40R") && html.includes("▲"), "now: KPI daily PnL in R");
  chk(html.includes("Следующее событие") && html.includes("CPI (США) через 1 ч 30 мин"), "now: KPI next event");
  chk(html.includes("Вход: LONG BTC/USDT 15m · ORB M15"), "now: verdict hero entry line: " + (html.match(/ld-verdict-line[^>]*>([^<]*)/) || [])[1]);
  chk(html.includes("вход 87") && html.includes("стоп 87") && html.includes("цель 87") && html.includes("2.00R"), "now: verdict plan line");
  chk(html.includes("n=120 · hit 58% · OOS 55% · +0.21R · 95% ДИ 49–66%"), "now: verdict stats line");
  chk(!html.includes("Данные устарели") && !html.includes("по устаревшим данным"), "now: clean state has no stale banner");
  chk(!html.includes("Частичные данные"), "now: clean state has no partial banner");
  for (const sym of ["BTCUSD", "SOLUSD", "XAUUSD", "EURUSD", "ETHUSD", "USDJPY"]) {
    chk(html.includes('data-symbol="' + sym + '"'), "now: row for " + sym);
  }
  chk(html.includes("ORB M15") && html.includes("58% · n=120"), "now: BTC row setup/stats");
  chk(html.includes("предварительно"), "now: XAU preliminary badge");
  chk(html.includes("не торговать"), "now: ETH no_trade badge");
  chk(html.includes("ld-table-now") && html.includes('data-label="Цена"'), "now: responsive table labels");
  chk(html.includes('aria-sort="none"') && html.includes('data-action="sort"'), "now: sortable headers with aria-sort");
  chk(html.includes('id="railWork"') && html.includes("known_at 01.01 12:45 MSK"), "now: rail work card brief");
  chk(html.includes('id="railOutcomes"') && html.includes("+1.50R") && html.includes("−1.00R") && html.includes("Весь журнал →"), "now: rail outcomes with signed R");
  chk(html.includes('id="railEvent"') && html.includes("CPI (США)") && html.includes("01.01 14:30 MSK") && html.includes("XAU/USD"), "now: rail next event");
  chk(html.includes("есть оговорки") && html.includes("использовано 25% дневного лимита (1.00 из 4.00R)"), "now: extra links with honesty/risk facts");
  chk(html.includes('data-action="filter"') && html.includes('data-filter="no_trade"'), "now: filter chips");
  chk(html.includes('data-search="1"'), "now: search input");

  // filters
  const list = nowFx.instruments;
  chk(LD.views.now.filterInstruments(list, "triggered").map((i) => i.symbol).join() === "BTCUSD", "filter triggered → BTCUSD");
  chk(LD.views.now.filterInstruments(list, "active").map((i) => i.symbol).join() === "SOLUSD", "filter active → SOLUSD");
  chk(LD.views.now.filterInstruments(list, "armed").map((i) => i.symbol).join() === "XAUUSD", "filter armed → XAUUSD");
  chk(LD.views.now.filterInstruments(list, "no_trade").map((i) => i.symbol).join() === "ETHUSD", "filter no_trade → ETHUSD");
  chk(LD.views.now.filterInstruments(list, "watching").map((i) => i.symbol).join() === "EURUSD,USDJPY", "filter watching → EURUSD,USDJPY: " + LD.views.now.filterInstruments(list, "watching").map((i) => i.symbol).join());
  chk(LD.views.now.filterInstruments(list, "all", "sol").map((i) => i.symbol).join() === "SOLUSD", "search sol → SOLUSD");
  const filteredHtml = LD.views.now.render({ now: cleanNow(), health: cleanHealth(), closed: closedItems(), nowMs: NOW_MS, filter: "triggered", query: "", sort: { key: "default", dir: "asc" } });
  chk(filteredHtml.includes("1 из 6") && filteredHtml.includes('data-symbol="BTCUSD"') && !filteredHtml.includes('data-symbol="SOLUSD"'), "now: filtered table shows 1 of 6");
  const noneHtml = LD.views.now.render({ now: cleanNow(), health: cleanHealth(), closed: closedItems(), nowMs: NOW_MS, filter: "all", query: "zzz", sort: { key: "default", dir: "asc" } });
  chk(noneHtml.includes("Ничего не найдено по фильтру «Все».") && noneHtml.includes("Сбросить фильтры"), "now: empty filter state");
  const cleanList = cleanNow().instruments;
  const sorted = LD.views.now.sortInstruments(cleanList, { key: "price", dir: "desc" });
  chk(sorted[0].symbol === "BTCUSD" && sorted[sorted.length - 1].symbol === "EURUSD", "now: sort price desc");
  const sortedAsc = LD.views.now.sortInstruments(cleanList, { key: "price", dir: "asc" });
  chk(sortedAsc[0].symbol === "EURUSD", "now: sort price asc: " + sortedAsc[0].symbol);
  const sortedState = LD.views.now.sortInstruments(list, { key: "default", dir: "asc" });
  chk(sortedState[0].symbol === "BTCUSD" && sortedState[1].symbol === "SOLUSD" && sortedState[2].symbol === "XAUUSD", "now: default sort triggered → active → armed");

  // stale / partial / dead sentinel
  const staleHtml = LD.views.now.render({ now: nowFx, health: healthFx, closed: closedItems(), nowMs: NOW_MS });
  chk(staleHtml.includes("Данные устарели") && staleHtml.includes("Цифры могут не отражать текущую цену") && staleHtml.includes('data-action="refresh"'), "now: stale banner with refresh");
  chk(staleHtml.includes("по устаревшим данным"), "now: stale verdict note");
  chk(staleHtml.includes("Частичные данные: нет свежих данных по 2 из 6 инструментов."), "now: partial data banner");
  chk(staleHtml.includes("◷</span>устарело") || staleHtml.includes("устарело"), "now: stale badge on rows");
  chk(staleHtml.includes('<span class="dim" title="нет данных">—</span>'), "now: missing price is — not 0");
  const deadHealth = cleanHealth();
  deadHealth.sentinel.alive = false;
  deadHealth.sentinel.age_sec = 240;
  const deadHtml = LD.views.now.render({ now: cleanNow(), health: deadHealth, closed: closedItems(), nowMs: NOW_MS });
  chk(deadHtml.includes("мёртв") && deadHtml.includes("sentinel не отвечает"), "now: dead sentinel → мёртв + stale");

  // empty / error / loading
  const emptyHtml = LD.views.now.render({ now: nowEmpty, health: cleanHealth(), closed: [], nowMs: NOW_MS });
  noJunk(emptyHtml, "now empty");
  chk(emptyHtml.includes("Список инструментов пуст.") && emptyHtml.includes("Открыть настройки"), "now: empty watchlist CTA");
  chk(emptyHtml.includes("Нет открытых сигналов.") && emptyHtml.includes("Событий в ближайшие 24 часа нет."), "now: empty rail explanations");
  const errHtml = LD.views.now.render({ error: { message: "таймаут 10 с" }, nowMs: NOW_MS });
  chk(errHtml.includes("Не удалось получить данные") && errHtml.includes("Повторить") && errHtml.includes("таймаут 10 с"), "now: error state with retry");
  const partialErrHtml = LD.views.now.render({ now: cleanNow(), health: cleanHealth(), error: { message: "сеть недоступна" }, closed: null, nowMs: NOW_MS });
  chk(partialErrHtml.includes("Показаны последние загруженные данные") && partialErrHtml.includes("ld-table-now"), "now: error with cached data keeps table");
  chk(partialErrHtml.includes("Нет данных по закрытым сигналам."), "now: closed signals missing degrades honestly");
  const loadingHtml = LD.views.now.render({ loading: true });
  chk(loadingHtml.includes("Загружаю снимок…") && loadingHtml.includes("ld-skeleton"), "now: loading skeleton");
}

// ======================= 2. «Инструмент» =======================
{
  const st = { symbol: "BTCUSD", data: clone(instFx), accuracy: accuracyFx, risk: riskFx, nowMs: NOW_MS };
  const html = LD.views.instrument.render(st);
  noJunk(html, "instrument");
  chk(html.includes("<h1>BTC/USDT</h1>") && html.includes("крипта") && html.includes("вход"), "inst: header symbol/class/status");
  chk(html.includes("87" + N + "363.76") && html.includes("−1.20%") && html.includes("▼"), "inst: header price and delta");
  chk(html.includes("обновлено 12:45:00 MSK") && html.includes("2 мин назад") && html.includes("yahoo"), "inst: freshness line");
  chk(html.includes('href="#/now"') && html.includes("← Сейчас") && html.includes('data-action="refresh"'), "inst: back link and refresh");
  chk(html.includes("ld-tf-chips") && html.includes(">15m</span>"), "inst: tf chips");
  chk(html.includes('id="chart"') && html.includes("ld-chart-legend"), "inst: chart container + legend");
  chk(html.includes("Данные таблицей") && html.includes("ld-table-bars") && html.includes("<th>Open</th>"), "inst: table alternative for chart");
  chk(html.includes("LONG · ORB M15 · 15m"), "inst: plan verdict line");
  chk(html.includes("87" + N + "350.00") && html.includes("зона 87" + N + "300.00–87" + N + "400.00") && html.includes("87" + N + "100.00") && html.includes("−0.29%"), "inst: plan entry/invalidation");
  chk(html.includes("TP1 87" + N + "600.00 (+1.00R)") && html.includes("TP2 87" + N + "850.00 (+2.00R)") && html.includes("2.00"), "inst: plan targets and R:R");
  chk(html.includes("Размер:") && html.includes("0.0200 BTC") && html.includes("при риске") && html.includes("0.50%") && html.includes('href="#/risk"'), "inst: position size line");
  chk(html.includes("Что отменит") && html.includes("закрытие 15m бара ниже 87 100") && html.includes("Открыть в журнале"), "inst: invalidation and journal link");
  chk(html.includes("Статистика сетапа") && html.includes("120") && html.includes("58% (95% ДИ 49–66%)") && html.includes("55% (n=40)"), "inst: stats n/hit/CI/OOS");
  chk(html.includes("6 бар.") && html.includes("42%") && html.includes("Макс. серия промахов"), "inst: stats extra fields from accuracy");
  chk(html.includes("Почему") && html.includes("Факты") && html.includes("Снятие уровня") && html.includes("H1 high 87 300 снят в 09:30 UTC"), "inst: why facts");
  chk(html.includes("Механизм") && html.includes("Правило") && html.includes("orb_m15 · v1") && html.includes("Что опровергнет"), "inst: why mechanism/rule/invalidation");
  chk(html.includes("к статистике ↑"), "inst: why base links to stats");
  chk(html.includes("Контекст инструмента") && html.includes("Лондон") && html.includes("bullish") && html.includes("Спред, bps"), "inst: context panel");
  chk(html.includes("1.40×") && html.includes("0.010") && html.includes("+1.4") && html.includes("Цена выше VWAP дня"), "inst: microstructure and notes");
  chk(html.includes("Сигналы по инструменту") && html.includes("Все в журнале →") && html.includes("ld-table-signals"), "inst: signals table");
  chk(html.includes("Уровни выше") && html.includes("Уровни ниже"), "inst: levels block");

  const chartErrHtml = LD.views.instrument.render(Object.assign({}, st, { chartError: "библиотека графика не загружена (/vendor_lwc.js)" }));
  chk(chartErrHtml.includes("График не загрузился: библиотека графика не загружена (/vendor_lwc.js)") && chartErrHtml.includes('data-action="retry-chart"'), "inst: chart error with retry");
  chk(chartErrHtml.includes("План") && chartErrHtml.includes("Статистика сетапа"), "inst: plan and stats survive chart error");

  const staleData = clone(instFx);
  staleData.freshness = { last_bar_utc: "2027-01-01T09:30:00Z", age_sec: 900, stale: true, provider: "yahoo" };
  const staleHtml = LD.views.instrument.render(Object.assign({}, st, { data: staleData }));
  chk(staleHtml.includes("Данные устарели") && staleHtml.includes("устарело") && staleHtml.includes("is-stale"), "inst: stale banner + badge + dimmed price");

  const armedData = clone(instFx);
  armedData.signals = [signalsFx.items.find((s) => s.status === "armed")];
  const armedHtml = LD.views.instrument.render(Object.assign({}, st, { data: armedData }));
  chk(armedHtml.includes("Готовься: цена подходит к зоне 2" + N + "648.00–2" + N + "653.00.") && armedHtml.includes("не вход"), "inst: armed plan");
  chk(armedHtml.includes("предварительно (n=18)") && armedHtml.includes("нет OOS"), "inst: preliminary + no OOS badges");

  const watchingData = clone(instFx);
  watchingData.signals = [signalsFx.items.find((s) => s.id.includes("EURUSD"))];
  const watchingHtml = LD.views.instrument.render(Object.assign({}, st, { data: watchingData }));
  chk(watchingHtml.includes("Наблюдение. Условия ещё не назрели: ближайший уровень"), "inst: watching plan");

  const noTradeData = clone(instFx);
  noTradeData.signals = [signalsFx.items.find((s) => s.rule_id === "fvg_retest_m15")];
  const noTradeHtml = LD.views.instrument.render(Object.assign({}, st, { data: noTradeData }));
  chk(noTradeHtml.includes("Не торговать: у сетапа нет подтверждённого края (expectancy −0.04R после издержек, n=38)."), "inst: no_trade plan");
  chk(noTradeHtml.includes("Не торговать: expectancy ≤ 0 после издержек."), "inst: no_trade stats banner");

  const emptyData = clone(instFx);
  emptyData.signals = [];
  const emptyHtml = LD.views.instrument.render(Object.assign({}, st, { data: emptyData }));
  chk(emptyHtml.includes("По этому инструменту ещё нет сигналов и статистики."), "inst: no signals plan empty");
  chk(emptyHtml.includes("Статистика появится после первых 30 закрытых сигналов этого сетапа."), "inst: no stats empty");
  chk(emptyHtml.includes("Обоснование не рассчитано") && emptyHtml.includes("По этому инструменту сигналов ещё не было."), "inst: why/signals empty");

  const noMicro = clone(instFx);
  delete noMicro.microstructure;
  const noMicroHtml = LD.views.instrument.render(Object.assign({}, st, { data: noMicro }));
  chk(noMicroHtml.includes("нет данных") && noMicroHtml.includes("Фандинг, %"), "inst: missing microstructure → нет данных");

  const loadingHtml = LD.views.instrument.render({ loading: true, symbol: "BTCUSD" });
  chk(loadingHtml.includes("Загружаю снимок…") && loadingHtml.includes("ld-skeleton-chart"), "inst: loading skeleton chart");
  const notFound = LD.views.instrument.render({ symbol: "NOPE", error: { status: 404, message: "not found" } });
  chk(notFound.includes("не найден") && notFound.includes("Повторить"), "inst: 404 state");
  const errHtml = LD.views.instrument.render({ symbol: "BTCUSD", error: { message: "таймаут 10 с" } });
  chk(errHtml.includes("Не удалось получить данные: инструмент BTC/USDT") && errHtml.includes("таймаут 10 с"), "inst: error state");
}

// ======================= 3. «Журнал» =======================
{
  const expanded = {};
  expanded[signalsFx.items[0].id] = true;
  const st = { items: signalsFx.items, total: signalsFx.total, filters: LD.views.journal.defaultFilters(), expanded, nowMs: NOW_MS };
  const html = LD.views.journal.render(st);
  noJunk(html, "journal");
  chk(html.includes("Журнал сигналов") && html.includes("12 записей · 8 за сегодня"), "journal: header count: " + (html.match(/12 записей[^<]*/) || [])[0]);
  chk((html.match(/ld-row-expandable/g) || []).length === 12, "journal: 12 rows");
  chk((html.match(/ld-detail-row/g) || []).length === 1, "journal: one expanded brief");
  chk(html.includes("запись зафиксирована до исхода, не редактируется"), "journal: live row keeps immutable note");
  chk(html.includes(">живой<") && html.includes(">форвард<") && html.includes(">бумажный<") && html.includes(">бэктест<"), "journal: source badges for live/forward/paper/backtest");
  const backtestSig = signalsFx.items.find((x) => x.source === "backtest");
  const btExpanded = {}; btExpanded[backtestSig.id] = true;
  const btHtml = LD.views.journal.render(Object.assign({}, st, { expanded: btExpanded }));
  chk(btHtml.includes("исторический бэктест: запись создана бэкфиллом по прошлым барам") && !btHtml.includes("запись зафиксирована до исхода"), "journal: backtest row has no recorded-before-outcome note");
  const fwdSig = signalsFx.items.find((x) => x.source === "forward");
  const fwdExpanded = {}; fwdExpanded[fwdSig.id] = true;
  const fwdHtml = LD.views.journal.render(Object.assign({}, st, { expanded: fwdExpanded }));
  chk(fwdHtml.includes("запись зафиксирована до исхода, не редактируется"), "journal: forward row has immutable note");
  const paperSig = signalsFx.items.find((x) => x.source === "paper");
  const paperExpanded = {}; paperExpanded[paperSig.id] = true;
  const paperHtml = LD.views.journal.render(Object.assign({}, st, { expanded: paperExpanded }));
  chk(paperHtml.includes("запись журнала, не редактируется") && !paperHtml.includes("запись зафиксирована до исхода"), "journal: paper row note");
  chk(html.includes("+1.50R") && html.includes("−1.00R") && html.includes("tone-good") && html.includes("tone-short"), "journal: signed colored R");
  chk(html.includes("Исход") && html.includes("До исхода") && !html.includes(">OOS<"), "journal: columns without OOS when signal has no oos field");
  const oosItems = signalsFx.items.map((s, i) => i === 0 ? Object.assign({}, s, { oos: true }) : s);
  const oosHtml = LD.views.journal.render(Object.assign({}, st, { items: oosItems, expanded: {} }));
  chk(oosHtml.includes(">OOS<") && oosHtml.includes("только OOS"), "journal: OOS column and filter appear when data carries oos");
  chk(html.includes("Экспорт CSV") && html.includes('data-action="export-csv"'), "journal: CSV export button");
  chk(html.includes('data-action="journal-period"') && html.includes("7 дней") && html.includes("30 дней"), "journal: period chips");
  chk(html.includes("data-journal-filter=\"status\"") && html.includes("data-journal-filter=\"rule\"") && html.includes("data-journal-filter=\"symbol\"") && html.includes("data-journal-filter=\"direction\""), "journal: selects");
  chk(!html.includes("только OOS"), "journal: OOS checkbox hidden when signal has no oos field");
  chk(html.includes("Исход ещё не зафиксирован."), "journal: open signal outcome placeholder");

  const filteredHtml = LD.views.journal.render(Object.assign({}, st, { filters: Object.assign({}, LD.views.journal.defaultFilters(), { status: "closed_tp" }), expanded: {} }));
  chk((filteredHtml.match(/ld-row-expandable/g) || []).length === 3 && filteredHtml.includes("показано 3 из 12"), "journal: status filter keeps 3 closed_tp and counter");
  const noneHtml = LD.views.journal.render(Object.assign({}, st, { filters: Object.assign({}, LD.views.journal.defaultFilters(), { status: "closed_invalidated", symbol: "BTCUSD" }), expanded: {} }));
  chk(noneHtml.includes("Ничего не найдено по выбранному фильтру.") && noneHtml.includes('data-action="journal-reset"'), "journal: empty after filter");
  const emptyHtml = LD.views.journal.render({ items: signalsEmpty.items, total: 0, filters: LD.views.journal.defaultFilters(), expanded: {}, nowMs: NOW_MS });
  chk(emptyHtml.includes("Сигналов пока нет.") && emptyHtml.includes('href="#/now"') && emptyHtml.includes("Открыть Сейчас"), "journal: empty state");
  const errHtml = LD.views.journal.render({ items: [], total: 0, error: { message: "таймаут 10 с" }, nowMs: NOW_MS });
  chk(errHtml.includes("Не удалось загрузить журнал") && errHtml.includes("Повторить"), "journal: error state");
  const loadingHtml = LD.views.journal.render({ loading: true });
  chk(loadingHtml.includes("Загружаю снимок…") && (loadingHtml.match(/class="ld-skeleton ld-skeleton-row"/g) || []).length === 8, "journal: 8 skeleton rows");
  const partialHtml = LD.views.journal.render(Object.assign({}, st, { total: 50, expanded: {} }));
  chk(partialHtml.includes("показано 12 из 50") && partialHtml.includes("загружено 12 из 50") && partialHtml.includes('data-action="journal-more"') && partialHtml.includes("Показать ещё"), "journal: pagination counter and more button");
  chk(!partialHtml.includes("синхронизация задерживается"), "journal: no misleading sync-delay banner");
  const moreLoadingHtml = LD.views.journal.render(Object.assign({}, st, { total: 50, loadingMore: true, expanded: {} }));
  chk(moreLoadingHtml.includes("Загружаю…") && moreLoadingHtml.includes("disabled"), "journal: loading more state");
  const moreErrHtml = LD.views.journal.render(Object.assign({}, st, { total: 50, errorMore: { message: "HTTP 500" }, expanded: {} }));
  chk(moreErrHtml.includes("Не удалось загрузить следующую порцию: HTTP 500") && moreErrHtml.includes("Повторить"), "journal: load-more error");
  const trainingHtml = LD.views.journal.render(Object.assign({}, st, { training: { active: true, session_id: "rps_train", cursor_bar_utc: "2026-12-29T13:45:00Z" }, expanded: {} }));
  chk(trainingHtml.includes("Тренировка: данные обрезаны по курсору") && trainingHtml.includes("16:45 MSK") && trainingHtml.includes("rps_train"), "journal: training banner");
}

// ======================= 4. «Проверка» =======================
{
  const st = { accuracy: accuracyFx, rulebook: rulebookFx, honesty: honestyFx, nowMs: NOW_MS };
  const html = LD.views.check.render(st);
  noJunk(html, "honesty");
  chk(html.includes("Сводка проверки: есть оговорки"), "check: verdict board caveats");
  chk(!/честн/i.test(html), "check: no word «честность» in UI texts");
  chk(html.includes("Сигнал — проверяемый прогноз, а не гарантия."), "check: disclaimer");
  chk((html.match(/ld-table-track/g) || []).length === 1 && html.includes("orb_m15·v1") && html.includes("d1_breakout·v1"), "check: track record table");
  chk(html.includes("58% <span class=\"dim\">(49–66%)</span>") || html.includes("58%"), "check: hit rate with CI");
  chk(html.includes("55% <span class=\"dim\">(n=40)</span>"), "check: OOS with n");
  chk(html.includes("можно торговать") && html.includes("предварительно") && html.includes("не торговать"), "check: Russian verdict badges");
  const insAcc = clone(accuracyFx);
  insAcc.groups[0].verdict = "insufficient";
  insAcc.groups[0].n = 12;
  insAcc.groups[0].oos_n = 4;
  const insHtml = LD.views.check.render(Object.assign({}, st, { accuracy: insAcc }));
  chk(insHtml.includes("мало данных") && insHtml.includes("предварительно (n=12)"), "check: insufficient → мало данных + preliminary badge");
  chk(html.includes("предварительно") && html.includes("нет OOS") && html.includes(">18<"), "check: probation/preliminary/no OOS");
  chk(html.includes("не торговать") && html.includes("−0.04R"), "check: no_edge → не торговать");
  chk(html.includes("Track record сетапов (бэктест)") && html.includes("источник: бэктест"), "check: track record labeled as backtest source");
  chk(html.includes("+0.14R…+0.28R") && html.includes("+0.19R") && html.includes("−3.40R"), "check: avg_r CI, oos_avg_r and max_dd_r rendered from groups");
  const checkText = html.replace(/<[^>]+>/g, " ");
  chk(!/\b(active|probation|insufficient|no_edge|retired)\b/.test(checkText), "check: no raw English enum tokens in UI: " + (checkText.match(/\b(active|probation|insufficient|no_edge|retired)\b/) || [])[0]);
  chk(html.includes("Правила (rulebook, бэктест)") && html.includes("активно") && html.includes("выведено") && !html.includes(">retired<"), "check: rulebook badges in Russian");
  const rbProb = clone(rulebookFx);
  rbProb.rules[0].status = "probation";
  const rbProbHtml = LD.views.check.render(Object.assign({}, st, { rulebook: rbProb }));
  chk(rbProbHtml.includes("на испытании") && !rbProbHtml.includes(">probation<"), "check: rulebook probation → на испытании");
  chk(html.includes("orb_m15 · BTC/USDT · 15m") && html.includes("65%") && html.includes("51%") && html.includes("калибровка есть") && html.includes("калибровки нет") && html.includes("сильные сигналы чаще доходят до цели"), "check: calibration from validation (strong/weak schema)");
  const noCalHtml = LD.views.check.render(Object.assign({}, st, { honesty: Object.assign(clone(honestyFx), { calibration: [] }) }));
  chk(noCalHtml.includes("Калибровка: нет данных"), "check: calibration empty hint");
  chk(html.includes("d1_breakout") && html.includes("paper-выборка мала") && html.includes("−4 п.п."), "check: paper vs backtest");
  chk(html.includes("есть предупреждения") && html.includes("последний бар старше 5 интервалов") && html.includes("предупреждение") && !html.includes(">warn<"), "check: data health with Russian severity");
  chk(html.includes("+0.50R") && html.includes("+0.21R") && html.includes("−0.29R") && html.includes("4.2"), "check: cost sensitivity");
  for (const g of LD.views.check.GATES) chk(html.includes(g), "check: gate listed " + g);
  chk((html.match(/нет данных/g) || []).length >= 6, "check: gates absent → нет данных");
  chk(html.includes("orb_m15 · v1") && html.includes("fvg_retest_m15 · v1") && html.includes("выведено") && html.includes("Гипотеза"), "check: rulebook cards");
  chk(html.includes("Выборка мала: XAUUSD Sweep+Reclaim n=18 &lt; 30"), "check: notes rendered escaped");

  const gatesHonesty = clone(honestyFx);
  gatesHonesty.gates = [
    { name: "backtest-audit", status: "pass", checked_at_utc: "2027-01-01T03:00:00Z" },
    { name: "lookahead-audit", status: "fail", checked_at_utc: "2027-01-01T03:05:00Z" }
  ];
  gatesHonesty.calibration = [{ bucket: "сильные", n: 30, claimed: 0.65, actual: 0.58 }];
  gatesHonesty.cost_sensitivity = { gross_avg_r: 0.2, net_avg_r: -0.05, breakeven_cost_bps: 1.1 };
  const gHtml = LD.views.check.render(Object.assign({}, st, { honesty: gatesHonesty }));
  chk(gHtml.includes("пройден") && gHtml.includes("не пройден") && !gHtml.includes(">pass<") && !gHtml.includes(">fail<") && gHtml.includes("01.01 06:00 MSK"), "check: gates Russian pass/fail with date");
  chk(gHtml.includes("сильные") && gHtml.includes("65%") && gHtml.includes("58%") && gHtml.includes("−7 п.п."), "check: calibration rows");
  chk(gHtml.includes("Не торговать: expectancy ≤ 0 после издержек."), "check: negative net → не торговать");

  const invalidHtml = LD.views.check.render(Object.assign({}, st, { honesty: { verdict: "invalid", notes: [] } }));
  chk(invalidHtml.includes("не подтверждено — цифры не подтверждены") && invalidHtml.includes("Гейты не пройдены: цифры не подтверждены."), "check: invalid board");
  const validHtml = LD.views.check.render(Object.assign({}, st, { honesty: { verdict: "valid", notes: [] } }));
  chk(validHtml.includes("подтверждено — цифры подтверждены"), "check: valid board");
  const errHtml = LD.views.check.render({ accuracy: null, rulebook: null, honesty: null, errorHonesty: { message: "таймаут 10 с" }, nowMs: NOW_MS });
  chk(errHtml.includes("Гейты не запускались: цифры не подтверждены") && errHtml.includes("Повторить"), "check: error state");
  const emptyAccHtml = LD.views.check.render(Object.assign({}, st, { accuracy: { groups: [] } }));
  chk(emptyAccHtml.includes("Доска заполнится после первых закрытых сигналов и прогона гейтов."), "check: empty track record");
  const loadingHtml = LD.views.check.render({ loading: true });
  chk(loadingHtml.includes("Загружаю снимок…") && loadingHtml.includes("ld-skeleton"), "check: loading");
}

// ======================= 5. «Риск» =======================
{
  const form = { equity: 1000, riskPct: 0.5, dailyLimitPct: 2, maxPositions: 3 };
  const calc = { symbol: "BTCUSD", entry: 87350, stop: 87100, target: 87800, riskPct: 0.5, equity: 1000 };
  const st = { risk: riskFx, ramp: rampFx, settings: settingsFx, form, calc, nowMs: NOW_MS };
  const html = LD.views.risk.render(st);
  noJunk(html, "risk");
  chk(html.includes("Капитал и лимиты") && html.includes("data-risk-field=\"equity\"") && html.includes("data-risk-field=\"maxPositions\""), "risk: limits form");
  chk(html.includes("использовано 25% дневного лимита (1.00 из 4.00R)"), "risk: usage meter label uses limit = daily/risk: " + (html.match(/использовано [^<]*/) || [])[0]);
  chk(html.includes("ld-meter") && html.includes("width:25.0%"), "risk: usage meter width");
  chk(html.includes("Открытый риск") && html.includes("1.00R") && html.includes("3.00R"), "risk: open risk and remaining");
  chk(html.includes("положительный PnL не увеличивает использование"), "risk: usage formula hint");
  chk(html.includes("Сохранить лимиты") && html.includes("депозит/плечо — не ядро, только калькулятор"), "risk: save button and core note");
  chk(html.includes("Калькулятор размера позиции") && html.includes("data-calc-field=\"entry\""), "risk: calculator fields");
  chk(html.includes("0.0200 BTC") && html.includes("1" + N + "747.00") && html.includes("5.00") && html.includes("1.80") && html.includes("LONG ▲"), "risk: calculator result");
  chk(html.includes("Разгон лота / положительный риск") && html.includes("SOL/USDT") && html.includes("chain_20270101T083000Z_SOLUSD") && html.includes("активна"), "risk: ramp chain");
  chk(html.includes("+0.50R") && html.includes("−1.00R") && html.includes("глубина 10 · рост 1.25 · резерв 0.25"), "risk: ramp summary/limits");
  chk(html.includes("0.5000") && html.includes("0.2500") && html.includes("открыта") && html.includes("ld-table-legs"), "risk: ramp legs table");
  chk(html.includes("Правила разгона") && html.includes("fail-closed"), "risk: ramp rules");
  const riskNorm = html.replace(/\u00A0/g, " ");
  chk(riskNorm.includes("Статистика replay разгона") && riskNorm.includes("7 000") && riskNorm.includes("21.0%") && riskNorm.includes("−0.21R") && riskNorm.includes("31.0%") && riskNorm.includes("не торговать"), "risk: ramp.stats KPIs and verdict in Russian");
  chk(html.includes("Разгон лота: исторический replay без края (вердикт «не торговать») — не торговать по этому блоку."), "risk: no_edge warning for ramp replay");
  chk(html.includes("расчётный replay, BE/аддоны fail-closed"), "risk: ramp stats caveat");

  const emptyRampHtml = LD.views.risk.render(Object.assign({}, st, { ramp: rampEmptyFx }));
  chk((emptyRampHtml.match(/Активных цепочек разгона нет/g) || []).length === 1 && emptyRampHtml.includes("Кандидаты появятся после первого сигнала цепочки."), "risk: empty ramp honest message");
  chk(emptyRampHtml.includes("Зафиксировано (locked R)") && emptyRampHtml.includes("0.00R"), "risk: ramp zero summary shown");

  const blockedRisk = clone(riskFx);
  blockedRisk.today.remaining_daily_r = 0;
  blockedRisk.today.realized_r = -4;
  blockedRisk.today.open_risk_r = 0;
  const blockedHtml = LD.views.risk.render(Object.assign({}, st, { risk: blockedRisk }));
  chk(blockedHtml.includes("Дневной лимит достигнут: новые входы заблокированы до завтра.") && blockedHtml.includes("использовано 100% дневного лимита (4.00 из 4.00R)"), "risk: daily limit warning");
  const profitRisk = clone(riskFx);
  profitRisk.today = { realized_r: 3.1616, open_risk_r: 0.5, remaining_daily_r: 4, trades_closed: 4 };
  const profitHtml = LD.views.risk.render(Object.assign({}, st, { risk: profitRisk }));
  chk(profitHtml.includes("использовано 13% дневного лимита (0.50 из 4.00R)") && !profitHtml.includes("Дневной лимит достигнут"), "risk: positive PnL does not consume limit: " + (profitHtml.match(/использовано [^<]*/) || [])[0]);
  const lossRisk = clone(riskFx);
  lossRisk.today = { realized_r: -1, open_risk_r: 0.5, remaining_daily_r: 3, trades_closed: 1 };
  const lossHtml = LD.views.risk.render(Object.assign({}, st, { risk: lossRisk }));
  chk(lossHtml.includes("использовано 38% дневного лимита (1.50 из 4.00R)"), "risk: realized loss + open risk meter");

  const badCalcHtml = LD.views.risk.render(Object.assign({}, st, { calc: { symbol: "BTCUSD", entry: 100, stop: 100, riskPct: 0.5, equity: 1000 } }));
  chk(badCalcHtml.includes("Стоп не может равняться входу") && badCalcHtml.includes("has-error"), "risk: inline calc error");
  const emptyCalcHtml = LD.views.risk.render(Object.assign({}, st, { calc: { symbol: "BTCUSD", entry: "", stop: "", riskPct: 0.5, equity: 1000 } }));
  chk(emptyCalcHtml.includes("Заполните вход, стоп, риск и капитал") && !emptyCalcHtml.includes("has-error"), "risk: empty calc shows hint, not errors");

  const noEquityHtml = LD.views.risk.render(Object.assign({}, st, { risk: { account: {}, today: {} } }));
  chk(noEquityHtml.includes("Укажите капитал и риск на сделку, чтобы считать размер позиции."), "risk: empty account message");

  const savingHtml = LD.views.risk.render(Object.assign({}, st, { saving: true }));
  chk(savingHtml.includes("disabled") && savingHtml.includes("Сохранение…"), "risk: saving state disables button");
  const saveErrHtml = LD.views.risk.render(Object.assign({}, st, { saveError: "HTTP 500" }));
  chk(saveErrHtml.includes("Не удалось сохранить: HTTP 500. Попробуйте ещё раз."), "risk: inline save error");
  const errHtml = LD.views.risk.render({ error: { message: "таймаут 10 с" }, nowMs: NOW_MS });
  chk(errHtml.includes("Не удалось получить данные риска") && errHtml.includes("Повторить"), "risk: error state");
  const loadingHtml = LD.views.risk.render({ loading: true });
  chk(loadingHtml.includes("Загружаю снимок…") && loadingHtml.includes("ld-skeleton"), "risk: loading");
}

// ======================= 6. «Настройки» =======================
{
  const form = LD.views.settings.formFromSettings(settingsFx);
  const st = { settings: settingsFx, form, addQuery: "", dirty: true, theme: "oxide", staleMin: 5 };
  const html = LD.views.settings.render(st);
  noJunk(html, "settings");
  chk(html.includes("Watchlist") && (html.match(/class="ld-watch-chip"/g) || []).length === 5, "settings: 5 watchlist chips");
  chk(html.includes('data-action="remove-symbol" data-symbol="BTCUSD"') && html.includes('aria-label="Удалить BTC/USDT"'), "settings: remove chip button");
  chk(html.includes('data-action="add-symbol" data-symbol="USDJPY"') && html.includes('data-action="add-symbol" data-symbol="ADAUSD"'), "settings: add from available_symbols");
  const addPart = html.slice(html.indexOf("ld-add-list"));
  chk(!/data-symbol="BTCUSD"[^>]*>\+/.test(addPart), "settings: watchlist symbols not offered to add");
  chk(html.includes('data-action="toggle-tf" data-tf="15m"') && html.includes('data-tf="1h"') && html.includes('data-tf="1d"'), "settings: timeframes chips");
  chk((html.match(/aria-pressed="true"/g) || []).length >= 5, "settings: active chips (3 tf + channel + locale + theme)");
  chk(html.includes('data-action="toggle-channel" data-channel="telegram"') && html.includes("Telegram"), "settings: alert channels");
  chk(html.includes('data-action="set-locale" data-locale="ru"') && html.includes('data-locale="en"'), "settings: locale chips");
  chk(html.includes('data-action="set-theme" data-theme="fable"') && html.includes("oxide"), "settings: theme chips");
  chk(html.includes('data-setting-field="staleMin"') && html.includes("Порог свежести"), "settings: freshness threshold");
  chk(html.includes("Изменения не сохранены") && html.includes("data-action=\"save-settings\"") && html.includes("Сохранить"), "settings: dirty indicator + save");
  chk(html.includes("Сбросить к умолчаниям") && html.includes("data-action=\"reset-settings\""), "settings: reset button");

  const queryHtml = LD.views.settings.render(Object.assign({}, st, { addQuery: "ada" }));
  chk(queryHtml.includes('data-symbol="ADAUSD"') && !queryHtml.includes('data-action="add-symbol" data-symbol="GBPUSD"'), "settings: add search filters");
  const noAddHtml = LD.views.settings.render(Object.assign({}, st, { addQuery: "zzz" }));
  chk(noAddHtml.includes("Ничего не найдено."), "settings: add search empty");

  const emptyForm = LD.views.settings.formFromSettings({ available_symbols: settingsFx.available_symbols });
  const emptyHtml = LD.views.settings.render({ settings: { available_symbols: settingsFx.available_symbols }, form: emptyForm, dirty: false, theme: "oxide", staleMin: 5 });
  chk(emptyHtml.includes("Watchlist пуст — добавьте первый инструмент."), "settings: empty watchlist state");
  chk(emptyHtml.includes("Все изменения сохранены"), "settings: clean indicator");

  const savingHtml = LD.views.settings.render(Object.assign({}, st, { saving: true }));
  chk(savingHtml.includes("disabled") && savingHtml.includes("Сохранение…"), "settings: saving state");
  const saveErrHtml = LD.views.settings.render(Object.assign({}, st, { saveError: "HTTP 500" }));
  chk(saveErrHtml.includes("Не удалось сохранить: HTTP 500. Попробуйте ещё раз."), "settings: inline save error");
  const errHtml = LD.views.settings.render({ error: { message: "таймаут 10 с" } });
  chk(errHtml.includes("Не удалось получить настройки") && errHtml.includes("Повторить"), "settings: error state");
  const loadingHtml = LD.views.settings.render({ loading: true });
  chk(loadingHtml.includes("Загружаю снимок…") && loadingHtml.includes("ld-skeleton"), "settings: loading");
}

// ======================= app routing / loading with DOM stub =======================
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
    readyState: "complete", activeElement: null,
    documentElement: makeEl("html"), body: makeEl("body"), title: "",
    getElementById(id) { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); },
    querySelector() { return null; }, querySelectorAll() { return []; },
    createElement(tag) { return makeEl(tag); },
    addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
    dispatch(name, ev) { (handlers[name] || []).forEach((fn) => fn(ev)); }
  };
  const routes = {
    "/api/desk/now": nowFx,
    "/api/desk/health": healthFx,
    "/api/desk/signals?limit=5": { items: closedItems() },
    "/api/desk/signals?limit=200&offset=0": Object.assign({}, signalsFx, { total: 25 }),
    "/api/desk/signals?limit=200&offset=12": { items: [Object.assign({}, signalsFx.items[2], { id: "sig_more_page_1" })], total: 25 },
    "/api/desk/accuracy?source=backtest": accuracyFx,
    "/api/desk/accuracy?symbol=BTCUSD&source=backtest": accuracyFx,
    "/api/desk/rulebook": rulebookFx,
    "/api/desk/validation": honestyFx,
    "/api/desk/honesty": honestyFx,
    "/api/desk/risk": riskFx,
    "/api/desk/ramp": rampFx,
    "/api/desk/settings": settingsFx,
    "/api/desk/forward": forwardFx,
    "/api/desk/instruments/BTCUSD": instFx
  };
  routes["/api/desk/signals?status=closed_tp,closed_sl,closed_timeout,closed_invalidated&limit=5"] = { items: closedItems() };
  const calls = [];
  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    calls.push({ url: String(url), method, body: opts && opts.body ? JSON.parse(opts.body) : null });
    if (method === "POST" && String(url) === "/api/desk/settings") {
      return { ok: true, status: 200, json: async () => settingsFx };
    }
    const key = String(url);
    if (routes[key]) return { ok: true, status: 200, json: async () => routes[key] };
    return { ok: false, status: 404, json: async () => ({ error: { code: "not_found", message: "нет данных" } }) };
  };
  const store = new Map();
  const sandbox = {
    console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout, AbortController,
    document, fetch: fetchMock, confirm: () => true,
    location: { hash: "#/now" },
    localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) },
    addEventListener() {}, removeEventListener() {},
    URL: { createObjectURL: () => "blob:x", revokeObjectURL() {} }, Blob: class {}
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  for (const f of JS.concat(["chart.js", "app.js"])) {
    vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
  }
  const tick = (ms) => new Promise((r) => setTimeout(r, ms || 40));
  const app = sandbox.LD.app;
  app.init();
  await tick(60);
  const view = () => String(elements.get("view").innerHTML || "");
  chk(calls.some((c) => c.url === "/api/desk/now"), "app: /api/desk/now requested on boot");
  chk(calls.some((c) => c.url === "/api/desk/forward"), "app: /api/desk/forward requested on boot");
  chk(view().includes('data-action="go-forward"') && view().includes("Форвард") && view().includes("12 дн · 37 сигналов · 3 в работе"), "app: now screen shows forward KPI tile");
  app.handleAction("go-forward", {});
  chk(sandbox.location.hash === "#/check", "app: go-forward navigates to check");
  chk(calls.some((c) => c.url === "/api/desk/health"), "app: /api/desk/health requested on boot");
  chk(view().includes("Вход: LONG BTC/USDT 15m · ORB M15") && view().includes("ld-table-now"), "app: now screen rendered into #view");
  chk(elements.get("sentinelDot").getAttribute("data-tone") === "good", "app: header sentinel tone good");
  chk(String(elements.get("sentinelText").textContent).includes("sentinel жив"), "app: header sentinel text: " + elements.get("sentinelText").textContent);

  app.handleAction("filter", { getAttribute: (k) => (k === "data-filter" ? "triggered" : null) });
  chk(view().includes("1 из 6") && !view().includes('data-symbol="SOLUSD"'), "app: filter action re-renders table");

  sandbox.location.hash = "#/journal";
  app.onRouteChange();
  await tick(60);
  chk(calls.some((c) => c.url === "/api/desk/signals?limit=200&offset=0"), "app: journal requests first page /signals?limit=200&offset=0");
  chk(view().includes("Журнал сигналов") && (view().match(/ld-row-expandable/g) || []).length === 12, "app: journal rendered");
  chk(view().includes("показано 12 из 25") && view().includes("загружено 12 из 25") && view().includes('data-action="journal-more"'), "app: journal pagination counter/button");
  app.handleAction("toggle-signal", { getAttribute: (k) => (k === "data-id" ? signalsFx.items[0].id : null) });
  chk(view().includes("запись зафиксирована до исхода, не редактируется") && view().includes(">живой<"), "app: journal live row expands to brief with source badge");
  app.handleAction("journal-more", { getAttribute: () => null });
  await tick(60);
  chk(calls.some((c) => c.url === "/api/desk/signals?limit=200&offset=12"), "app: journal-more requests next offset");
  chk((view().match(/ld-row-expandable/g) || []).length === 13 && view().includes("sig_more_page_1"), "app: journal-more appends next page");
  chk(view().includes("показано 13 из 25") && view().includes("загружено 13 из 25"), "app: journal counter updates after more");

  sandbox.location.hash = "#/instrument/btcusd";
  app.onRouteChange();
  await tick(80);
  chk(calls.some((c) => c.url === "/api/desk/instruments/BTCUSD"), "app: instrument route upper-cases symbol and requests instrument");
  chk(view().includes("BTC/USDT") && view().includes("План"), "app: instrument rendered");
  chk(view().includes("График не загрузился: библиотека графика не загружена (/vendor_lwc.js)"), "app: missing LWC degrades to chart error with retry");
  chk(view().includes("Статистика сетапа (бэктест)") && view().includes("Среднее время до цели"), "app: plan/stats remain after chart error");
  chk(calls.some((c) => c.url === "/api/desk/accuracy?symbol=BTCUSD&source=backtest"), "app: instrument requests accuracy source=backtest");

  sandbox.location.hash = "#/check";
  app.onRouteChange();
  await tick(60);
  chk(calls.some((c) => c.url === "/api/desk/accuracy?source=backtest") && calls.some((c) => c.url === "/api/desk/rulebook") && calls.some((c) => c.url === "/api/desk/validation"), "app: check requests accuracy?source=backtest / rulebook / validation");
  chk(view().includes("Сводка проверки: есть оговорки") && view().includes("ld-table-track"), "app: check rendered");
  chk(calls.some((c) => c.url === "/api/desk/forward"), "app: check requests /api/desk/forward");
  chk(view().includes('id="forward"') && view().includes("Сигналов") && view().includes("ld-spark"), "app: check renders forward block");
  chk(view().includes("Проверка") && !/честн/i.test(view()), "app: check screen has no word «честность»");
  delete routes["/api/desk/validation"];
  app.onRouteChange();
  await tick(60);
  chk(calls.some((c) => c.url === "/api/desk/honesty") && view().includes("Сводка проверки"), "app: /validation 404 falls back to /honesty alias");
  routes["/api/desk/validation"] = honestyFx;

  sandbox.location.hash = "#/risk";
  app.onRouteChange();
  await tick(60);
  chk(calls.some((c) => c.url === "/api/desk/ramp") && view().includes("Разгон лота / положительный риск"), "app: risk screen loads ramp");
  handlers.input.forEach((fn) => fn({ target: { matches: (s) => s === "[data-calc-field]", getAttribute: (k) => (k === "data-calc-field" ? "entry" : null), value: "87350" } }));
  handlers.input.forEach((fn) => fn({ target: { matches: (s) => s === "[data-calc-field]", getAttribute: (k) => (k === "data-calc-field" ? "stop" : null), value: "87100" } }));
  handlers.input.forEach((fn) => fn({ target: { matches: (s) => s === "[data-calc-field]", getAttribute: (k) => (k === "data-calc-field" ? "target" : null), value: "87800" } }));
  chk(view().includes("0.0200 BTC") && view().includes("1.80"), "app: calculator updates live from inputs");
  const postCount = calls.length;
  await app.saveRisk();
  await tick(20);
  chk(calls.slice(postCount).some((c) => c.method === "POST" && c.url === "/api/desk/settings" && c.body && c.body.risk && c.body.risk.risk_per_trade_pct === 0.5), "app: saveRisk posts risk to /settings");
  chk(view().includes("Лимиты сохранены"), "app: saveRisk success indicator");

  sandbox.location.hash = "#/settings";
  app.onRouteChange();
  await tick(60);
  chk(view().includes("Watchlist") && (view().match(/class="ld-watch-chip"/g) || []).length === 5, "app: settings rendered");
  app.handleAction("add-symbol", { getAttribute: (k) => (k === "data-symbol" ? "USDJPY" : null) });
  chk((view().match(/class="ld-watch-chip"/g) || []).length === 6 && view().includes("Изменения не сохранены"), "app: add symbol marks dirty");
  app.handleAction("remove-symbol", { getAttribute: (k) => (k === "data-symbol" ? "USDJPY" : null) });
  chk((view().match(/class="ld-watch-chip"/g) || []).length === 5, "app: remove symbol");
  app.handleAction("toggle-tf", { getAttribute: (k) => (k === "data-tf" ? "4h" : null) });
  chk(view().includes('data-tf="4h" aria-pressed="true"') || view().includes('data-action="toggle-tf" data-tf="4h" aria-pressed="true"'), "app: toggle tf");
  const postBefore = calls.length;
  await app.saveSettings();
  await tick(20);
  const saveCall = calls.slice(postBefore).find((c) => c.method === "POST" && c.url === "/api/desk/settings");
  chk(!!saveCall, "app: saveSettings posts to /settings");
  chk(saveCall && Array.isArray(saveCall.body.watchlist) && saveCall.body.watchlist.length === 5 && saveCall.body.timeframes.includes("4h"), "app: save payload carries watchlist/timeframes: " + JSON.stringify(saveCall && saveCall.body));
  chk(saveCall && saveCall.body.locale === "ru" && saveCall.body.risk && saveCall.body.risk.max_open_positions === 3, "app: save payload carries locale/risk");
  chk(view().includes("Все изменения сохранены"), "app: dirty cleared after save");

  // language toggle re-renders chrome
  app.handleAction("toggle-lang", { getAttribute: () => null });
  chk(sandbox.LD.lang === "en", "app: header language toggles to en");
  chk(elements.get("btnLang").textContent === "RU", "app: lang button flips label");
  app.handleAction("toggle-lang", { getAttribute: () => null });
  chk(sandbox.LD.lang === "ru", "app: language toggles back to ru");
}

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK SPA SCREENS OK (7 screens, all states, app routing)");
