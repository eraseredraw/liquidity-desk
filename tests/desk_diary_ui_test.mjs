// Trader diary UI checks (HOME-25): controls in expanded journal row,
// summary cards, weekly system-vs-you table, empty state, escaping.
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

const signalsFx = fixture("signals.json");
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
const U = LD.ui;

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const norm = (v) => String(v).replace(/\u00A0/g, " ");
const textOf = (html) => norm(html).replace(/<[^>]+>/g, " ");
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);

const firstId = signalsFx.items[0].id;
const secondId = signalsFx.items[1].id;
const thirdId = signalsFx.items[2].id;

const journalState = (over) => Object.assign({
  items: clone(signalsFx.items), total: signalsFx.total,
  filters: LD.views.journal.defaultFilters(), expanded: {}, nowMs: NOW_MS
}, over || {});

const summaryFx = {
  took_n: 2, skipped_n: 1, against_n: 1, marked_n: 4,
  total_signals: 10, system_closed_n: 8,
  discipline_share: 0.4,
  discipline_share_def: "доля сигналов с отметкой среди всех сигналов периода",
  you_r: 1.2, system_r: 2.5, missed_r: 1.0, missed_n: 1,
  against_r: 0.3, delta_r: -1.3, unspecified_n: 1
};
const weeksFx = {
  weeks: [
    {
      week_start: "2026-12-28", system_r: 2.5, system_closed_n: 6,
      you_r: 1.2, took_n: 2, skipped_n: 1, against_n: 1, marked_n: 4,
      missed_r: 1.0, missed_n: 1, against_r: 0.3, delta_r: -1.3, unspecified_n: 1
    },
    {
      week_start: "2026-12-21", system_r: -0.5, system_closed_n: 2,
      you_r: null, took_n: 0, skipped_n: 0, against_n: 0, marked_n: 0,
      missed_r: 0.0, missed_n: 0, against_r: 0.0, delta_r: null, unspecified_n: 0
    }
  ],
  weeks_requested: 8,
  note: "Неделя — по времени сигнала (known_at UTC, понедельник 00:00 UTC)."
};
const entriesFx = [
  {
    signal_id: firstId, action: "took", note: "взял по плану", outcome_r: 1.2,
    created_utc: "2027-01-01T09:00:00Z", updated_utc: "2027-01-01T09:00:00Z",
    signal: { rule: "orb_m15", symbol: "BTCUSD", tf: "15m", direction: "long" }
  },
  {
    signal_id: secondId, action: "skipped", note: null, outcome_r: null,
    created_utc: "2027-01-01T09:05:00Z", updated_utc: "2027-01-01T09:05:00Z",
    signal: { rule: "sweep_reclaim_m15", symbol: "SOLUSD", tf: "15m", direction: "short" }
  },
  {
    signal_id: thirdId, action: "against", note: "пошёл против", outcome_r: -0.4,
    created_utc: "2027-01-01T09:10:00Z", updated_utc: "2027-01-01T09:10:00Z",
    signal: { rule: "sweep_reclaim_m15", symbol: "XAUUSD", tf: "15m", direction: "long" }
  }
];
const diaryFx = { entries: entriesFx, summary: summaryFx, weekly: weeksFx, loading: false, error: null };

// ======================= 1. empty state =======================
{
  const html = LD.views.journal.render(journalState({ diary: { entries: [], summary: null, weekly: null } }));
  noJunk(html, "journal diary empty");
  chk(html.includes("Дневник: система vs ты"), "diary: block title");
  chk(html.includes("Пока пусто — отмечай сигналы, и здесь появится сверка"), "diary: empty title");
  chk(!/честн/i.test(html), "diary: no word «честность»");
  chk(html.includes('id="diaryPanel"'), "diary: panel id");

  // без поля diary (старые вызовы) — тоже пустое состояние без мусора
  const noDiary = LD.views.journal.render(journalState({}));
  noJunk(noDiary, "journal without diary state");
  chk(noDiary.includes("Пока пусто — отмечай сигналы, и здесь появится сверка"), "diary: empty state without diary field");

  const zeroSummary = {
    took_n: 0, skipped_n: 0, against_n: 0, marked_n: 0, total_signals: 3,
    discipline_share: 0, you_r: null, system_r: 0, missed_r: 0, against_r: 0, delta_r: null,
    unspecified_n: 0, discipline_share_def: "доля сигналов с отметкой среди всех сигналов периода"
  };
  const withSignals = LD.views.journal.render(journalState({
    diary: { entries: [], summary: zeroSummary, weekly: { weeks: [], note: "n" } }
  }));
  noJunk(withSignals, "diary empty with journal signals");
  chk(withSignals.includes("Пока пусто — отмечай сигналы, и здесь появится сверка") &&
    withSignals.includes("Сигналов в журнале за период: 3"), "diary: empty hint mentions signal count");
}

// ======================= 2. summary cards & weekly table =======================
{
  const html = LD.views.journal.render(journalState({ diary: diaryFx }));
  noJunk(html, "journal diary data");
  chk(!/честн/i.test(html), "diary data: no word «честность»");
  chk(html.includes("Ты, R") && html.includes("Система, R") && html.includes("Упущено, R") &&
    html.includes("Разница (ты − система), R"), "diary: summary card labels");
  const text = textOf(html).replace(/\s+/g, " ");
  chk(text.includes("+1.20R"), "diary: you_r value shown");
  chk(text.includes("+2.50R"), "diary: system_r value shown");
  chk(text.includes("+1.00R"), "diary: missed_r value shown");
  chk(text.includes("−1.30R"), "diary: delta_r value shown");
  chk(text.includes("40%"), "diary: discipline share percent");
  chk(text.includes("доля сигналов с отметкой среди всех сигналов периода"), "diary: discipline share definition labelled");
  chk(text.includes("взял 2") && text.includes("пропустил 1") && text.includes("против 1"), "diary: counters");
  chk(text.includes("отмечено 4 из 10 сигналов периода"), "diary: marked/total counter");
  chk(html.includes("без своего результата: 1"), "diary: unspecified warning");
  chk(html.includes("2026-12-28") && html.includes("2026-12-21"), "diary: weekly rows");
  chk(html.includes("Неделя (пн, UTC)") && html.includes("Система R") && html.includes("Ты R") &&
    html.includes("Разница") && html.includes("Взял") && html.includes("Пропустил") &&
    html.includes("Против") && html.includes("Против R") && html.includes("Упущено R"), "diary: weekly table headers");
  chk(html.includes("ld-table-diary"), "diary: weekly table class");
  chk(html.includes("по неделям, UTC"), "diary: panel aside");
  chk(html.includes("Неделя — по времени сигнала"), "diary: methodology note shown");
  // неделя без отметок: you_r/delta_r = null → «—», без NaN/undefined
  const row2 = html.slice(html.indexOf("2026-12-21"));
  chk(row2.includes("—"), "diary: null week shows dash");
}

// ======================= 3. controls in expanded row =======================
{
  const expanded = {};
  expanded[firstId] = true;
  expanded[secondId] = true;
  expanded[thirdId] = true;
  expanded[signalsFx.items[4].id] = true;
  const html = LD.views.journal.render(journalState({ diary: diaryFx, expanded }));
  noJunk(html, "journal diary controls");
  chk(html.includes("Взял") && html.includes("Пропустил") && html.includes("Против системы"), "diary: action buttons");
  chk(html.includes('data-action="diary-action"') && html.includes('data-diary-action="took"') &&
    html.includes('data-diary-action="skipped"') && html.includes('data-diary-action="against"'), "diary: action data attrs");

  const diaryChunk = (src, sid) => {
    const marker = 'data-diary-signal="' + sid + '"';
    const start = src.indexOf(marker);
    if (start < 0) return "";
    const next = src.indexOf('data-diary-signal="', start + marker.length);
    return src.slice(start, next < 0 ? src.length : next);
  };

  // активная «Взял» + заметка + результат
  const tookChunk = diaryChunk(html, firstId);
  chk(tookChunk.includes('data-diary-action="took"') && tookChunk.includes('aria-pressed="true"'), "diary: active action pressed");
  chk(tookChunk.includes('ld-diary-chip on'), "diary: active chip class");
  chk(tookChunk.includes('value="взял по плану"'), "diary: note value prefilled");
  chk(tookChunk.includes('data-diary-r="' + firstId + '"') && tookChunk.includes('value="1.2"'), "diary: outcome_r prefilled for took");
  chk(tookChunk.includes('data-action="diary-save"') && tookChunk.includes('data-action="diary-reset"'), "diary: save/reset buttons when entry exists");

  // «Пропустил» — поле результата скрыто
  const skipChunk = diaryChunk(html, secondId);
  chk(!skipChunk.includes('data-diary-r="' + secondId + '"'), "diary: no outcome field for skipped");
  chk(skipChunk.includes('data-diary-action="skipped"'), "diary: skipped buttons present");
  chk(skipChunk.includes('data-action="diary-reset"'), "diary: skipped row has reset");

  // «Против системы» — поле результата есть
  const againstChunk = diaryChunk(html, thirdId);
  chk(againstChunk.includes('data-diary-r="' + thirdId + '"') && againstChunk.includes('value="-0.4"'), "diary: outcome_r for against");

  // строка без отметки — кнопки есть, сброса/сохранения нет
  const plainId = signalsFx.items[4].id;
  const plainChunk = diaryChunk(html, plainId);
  chk(plainChunk.includes('data-diary-action="took"'), "diary: plain row has action buttons");
  chk(!plainChunk.includes('data-action="diary-reset"') && !plainChunk.includes('data-action="diary-save"'), "diary: plain row has no reset/save");
  chk(plainChunk.includes('data-diary-note="' + plainId + '"'), "diary: plain row note input");
  chk(plainChunk.includes('data-diary-r="' + plainId + '"'), "diary: plain row outcome input");

  // бейджи в свёрнутых строках
  const collapsed = LD.views.journal.render(journalState({ diary: diaryFx, expanded: {} }));
  noJunk(collapsed, "journal diary badges");
  chk(collapsed.includes('data-diary-mark="took"') && collapsed.includes('data-diary-mark="skipped"') &&
    collapsed.includes('data-diary-mark="against"'), "diary: row marks for each action");
  chk(collapsed.includes(">взял<") && collapsed.includes(">пропустил<") && collapsed.includes(">против<"), "diary: mark labels");
}

// ======================= 4. draft, saving, errors, escaping =======================
{
  const draftState = {
    diary: diaryFx,
    diaryDraft: { [firstId]: { note: "черновик <script>alert(1)</script>", outcome_r: "2.5" } }
  };
  const expanded = {};
  expanded[firstId] = true;
  const html = LD.views.journal.render(journalState(Object.assign({ expanded }, draftState)));
  noJunk(html, "diary draft");
  chk(!html.includes("<script>alert(1)</script>"), "diary: draft note escaped");
  chk(html.includes("черновик &lt;script&gt;"), "diary: escaped draft value present");
  chk(html.includes('value="2.5"'), "diary: draft outcome overrides entry");

  const savingHtml = LD.views.journal.render(journalState({
    diary: diaryFx, expanded, diarySaving: firstId
  }));
  noJunk(savingHtml, "diary saving");
  chk(savingHtml.includes("Сохранение…"), "diary: saving indicator");
  chk(savingHtml.includes(" disabled"), "diary: buttons disabled while saving");

  const errHtml = LD.views.journal.render(journalState({
    diary: diaryFx, expanded, diaryError: { sid: firstId, message: "Результат в R должен быть числом" }
  }));
  noJunk(errHtml, "diary per-signal error");
  chk(errHtml.includes("Результат в R должен быть числом"), "diary: validation error shown");
  chk(errHtml.includes('role="alert"'), "diary: error has alert role");

  const loadErrHtml = LD.views.journal.render(journalState({
    diary: { entries: [], summary: null, weekly: null, error: { message: "HTTP 500" } }
  }));
  noJunk(loadErrHtml, "diary load error");
  chk(loadErrHtml.includes("Не удалось загрузить дневник: HTTP 500"), "diary: load error message");
  chk(loadErrHtml.includes('data-action="diary-retry"'), "diary: retry button");

  const noteWithMarkup = LD.views.journal.render(journalState({
    diary: {
      entries: [{ signal_id: firstId, action: "took", note: "<img src=x onerror=1>", outcome_r: null }],
      summary: summaryFx, weekly: weeksFx
    },
    expanded
  }));
  noJunk(noteWithMarkup, "diary escaped entry note");
  chk(!noteWithMarkup.includes("<img src=x"), "diary: entry note escaped");
  chk(noteWithMarkup.includes("&lt;img src=x onerror=1&gt;"), "diary: escaped note value");
}

// ======================= 5. summary edge cases =======================
{
  // только skipped: you_r = 0.00R, delta = -system
  const skippedOnly = {
    entries: [{ signal_id: firstId, action: "skipped", note: null, outcome_r: null }],
    summary: {
      took_n: 0, skipped_n: 1, against_n: 0, marked_n: 1, total_signals: 2,
      discipline_share: 0.5, discipline_share_def: "доля сигналов с отметкой среди всех сигналов периода",
      you_r: 0, system_r: 1.5, missed_r: 1.5, against_r: 0, delta_r: -1.5, unspecified_n: 0
    },
    weekly: {
      weeks: [{
        week_start: "2026-12-28", system_r: 1.5, you_r: 0, delta_r: -1.5,
        took_n: 0, skipped_n: 1, against_n: 0, marked_n: 1,
        missed_r: 1.5, against_r: 0, unspecified_n: 0
      }],
      note: "n"
    }
  };
  const html = LD.views.journal.render(journalState({ diary: skippedOnly }));
  noJunk(html, "diary skipped only");
  const text = textOf(html);
  chk(text.includes("0.00R"), "diary: zero you_r rendered as 0.00R");
  chk(text.includes("−1.50R"), "diary: negative delta rendered");

  // загрузка без данных — скелетон
  const loadingHtml = LD.views.journal.render(journalState({
    diary: { entries: [], summary: null, weekly: null, loading: true }
  }));
  noJunk(loadingHtml, "diary loading");
  chk(loadingHtml.includes("ld-skeleton-kpi") && loadingHtml.includes("Дневник: система vs ты"), "diary: loading skeleton");
}

// файлы представления не содержат слова «честность»
{
  for (const f of ["views-journal.js", "app.js"]) {
    const src = readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8");
    chk(!/честн/i.test(src), f + ": no word «честность»");
  }
}

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK DIARY UI OK (controls, summary cards, weekly table, empty state, escaping)");
