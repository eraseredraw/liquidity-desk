/* LIQUIDITY DESK — выбор языка интерфейса: русский (по умолчанию) и английский.
 *
 * Подключается в <head> до mode.js, чтобы язык применился без вспышки и
 * переключатель режима сразу подписался правильно. Выбор запоминается в
 * localStorage и переносится между страницами; ?lang=en перекрывает
 * сохранённое (удобно для скриншотов).
 *
 * Разметка:
 *   <span data-i18n="key">текст</span>              — подменить textContent
 *   <span data-i18n-html="key">…<b>…</b></span>     — подменить innerHTML
 *   <input data-i18n-placeholder="key">             — placeholder
 *   <a data-i18n-title="key">                       — title
 *   <button data-i18n-aria="key">                   — aria-label
 *
 * В JS: LD_I18N.t("key", {n: 3}) и событие "ld:lang" на document.
 */
(function () {
  "use strict";

  var KEY = "ld_lang";
  var LANGS = ["ru", "en"];

  var DICT = {
    ru: {
      "loading": "загрузка…",
      "brand": "ОКСИД",
      "mode.simple": "Просто",
      "mode.detail": "Детально",
      "mode.aria": "Режим отображения",
      "lang.aria": "Язык интерфейса",

      "v2.title": "ОКСИД // решение",
      "v2.decision": "решение",
      "v2.fresh": "свежесть",
      "v2.session": "сессия",
      "v2.tab.plan": "ПЛАН",
      "v2.tab.journal": "ЖУРНАЛ",
      "v2.tab.deep": "ГЛУБЖЕ",
      "v2.tab.settings": "НАСТРОЙКИ",
      "v2.hero.initial": "…",
      "v2.hero.reading": "читаю снимок",
      "v2.plan.title": "Что делать сейчас",
      "v2.proj.title": "Условные сценарии (УСЛ)",
      "v2.proj.hint": "Взгляд вперёд: это не сработавший сигнал и не ордер. Метка УСЛ показывает уровень, где сценарий станет входом.",
      "v2.proj.empty": "Условных сценариев в последнем снимке нет.",
      "v2.proj.long": "лонг",
      "v2.proj.short": "шорт",
      "v2.proj.observe": "наблюдение",
      "v2.feeds.ok": "фиды ok",
      "v2.feeds.bad": "фиды: {n} пробл.",
      "v2.help.side": "SHORT — сценарий вниз, LONG — вверх; метка не ордер. Подробнее: /faq#ema",
      "v2.ind.title": "Индикатор входа",
      "v2.ind.hint": "Скор 0–100 — эвристическая сходимость тренда, холдаута, сигнала движка, близости зоны, сессии и новостей. Это не вероятность прибыли и не ордер: подтверждённого net-эджа по истории нет, издержки — оценка. Сначала демо и риск ≤ 0.5–2% на сделку.",
      "v2.ind.empty": "Нет данных индикатора.",
      "v2.ind.action.entry": "ВХОД",
      "v2.ind.action.watch": "ЖДАТЬ ЗОНУ",
      "v2.ind.action.observe": "НАБЛЮДАТЬ",
      "v2.ind.action.none": "НЕТ НАПРАВЛЕНИЯ",
      "v2.ind.planLine": "план: {trigger} · SL {sl} · TP {tp} · RR 1:{rr}",
      "v2.ind.conditional": "условно, не ордер",
      "v2.ind.scoreShort": "скор {score}/100",
      "v2.ind.verified": "эдж подтверждён",
      "v2.ind.unverified": "эдж не подтверждён",
      "v2.ind.event": "событие: {title} · через {mins} мин · размах {range} · {src}, замеров {n}",
      "v2.journal.title": "Журнал планов",
      "v2.journal.export": "Экспорт JSON",
      "v2.journal.import": "Импорт JSON",
      "v2.journal.importBad": "Файл не похож на журнал",
      "v2.journal.setup": "сетап {setup}",
      "v2.journal.addons": "аддоны: план {planned} · факт {actual}",
      "v2.journal.addonPlus": "+ аддон",
      "v2.journal.addonMinus": "− аддон",
      "v2.journal.clear": "Очистить",
      "v2.journal.hint": "Журнал синхронизируется с сервером и доступен с телефона. Экспорт/импорт — JSON-файл.",
      "v2.settings.title": "Капитал и риск",
      "v2.settings.equity": "депозит, $",
      "v2.settings.risk": "риск на сделку, %",
      "v2.settings.hint": "Лот считается так: риск в долларах / расстояние до стопа. Округление вниз до шага 0.01 — лучше недобрать, чем перебрать.",
      "v2.rules.title": "Что считается «можно»",
      "v2.rules.body": "Сигнал движка есть · правило подтверждено на новых данных · новостного вето нет · уровень входа задан. Всё остальное показывается как «ждать» с конкретным условием.",
      "v2.deep.calibration": "Калибровка",
      "v2.calibration.title": "Калибровка предикторов · закрытые H1-бары",
      "v2.calibration.note": "Brier по трём классам сценария, hit-rate по conviction 1–5, reliability «заявленная вероятность → факт» и событийный драйвер отдельно от base. Живой архив и walk-forward реплей считаются раздельно. Выборки меньше 10 помечены «мало данных» — это копилка, не вывод. Пороги задним числом не меняются.",

      "session.london": "Лондон",
      "session.london_ny": "Лондон × Нью-Йорк",
      "session.newyork": "Нью-Йорк",
      "session.late": "поздно, тонко",
      "session.asia": "Азия",

      "fresh.unknown": "снимок ?",
      "fresh.min": "снимок {n} мин",
      "fresh.hour": "снимок {n} ч",
      "fresh.day": "снимок {n} дн",

      "v2.hero.can": "Можно входить: {list}",
      "v2.hero.none": "Сейчас входить некуда",
      "v2.hero.canWhy": "Позиция посчитана под депозит ${equity} и риск {risk}% на сделку.",
      "v2.hero.waitWhy": "{n} инструментов с направлением, но условия входа не выполнены. Смотри, чего ждём.",
      "v2.hero.noDir": "Направления нет ни по одному инструменту. Ждать — это тоже решение.",

      "v2.card.entry": "вход {entry} · отмена {stop} · цель {target}",
      "v2.card.condEntry": "условный план (не сигнал): вход {entry} · стоп {stop} · цель {target}",
      "v2.card.proj": "УСЛ {level} · {side} · условно, не ордер",
      "v2.card.waitAbove": "ждать закрытия H1 выше {level}",
      "v2.card.waitBelow": "ждать закрытия H1 ниже {level}",
      "v2.card.noLevel": "уровень входа не задан — ждём сигнал",
      "v2.card.skip": "пропуск — нет данных для плана",
      "v2.card.minLot": "минимальный лот 0.01: риск выше лимита, это не размер позиции",
      "v2.card.minLotDeposit": "лот 0.01* не влезает в риск {risk}%: нужен депозит ~${deposit} · это не размер позиции",
      "tag.long": "ЛОНГ",
      "tag.short": "ШОРТ",
      "tag.wait": "ЖДАТЬ",
      "v2.kv.lot": "лот",
      "v2.kv.risk": "риск $",
      "v2.kv.reward": "цель $",
      "v2.kv.rr": "R:R",
      "v2.kv.dist": "до входа",
      "v2.kv.contract": "контракт",
      "v2.card.add": "Записать в журнал",

      "v2.journal.count": "{n} записей",
      "v2.journal.empty": "Пока пусто. Запиши план из вкладки «План» — это и есть статистика, которой не хватает.",
      "v2.journal.meta": "{at} · вход {entry} · стоп {stop} · цель {target} · {lots} лот · {status}",
      "v2.journal.delete": "Удалить",
      "v2.journal.confirm": "Удалить все записи журнала?",
      "v2.journal.status.open": "открыт",

      "v2.status.snapshot": "снимок {at} UTC · {n} инструментов",
      "v2.error": "ошибка: {msg}",

      "v2.tab.screen": "СКРИНЕР",
      "nav.screen": "СКРИНЕР",
      "nav.classic": "КЛАССИКА",

      "shell.menu": "МЕНЮ",
      "shell.menu.aria": "Навигация по разделам",
      "shell.nav.overview": "ОБЗОР",
      "shell.nav.market": "РЫНОК",
      "shell.nav.screen": "Скринер",
      "shell.nav.chart": "График",
      "shell.nav.zonesMap": "Карта зон",
      "shell.nav.zones": "ЗОНЫ",
      "shell.nav.reversals": "Развороты",
      "shell.nav.breakouts": "Пробои (train/test)",
      "shell.nav.agents": "АГЕНТЫ",
      "shell.nav.seats": "Совет мест",
      "shell.nav.pipeline": "Конвейер E3",
      "shell.nav.llmReview": "Бык/Медведь/Судья",
      "shell.nav.oracle": "Оракул",
      "shell.nav.validation": "ПРОВЕРКА",
      "shell.nav.devOosHoldout": "DEV→OOS→HOLDOUT",
      "shell.nav.wfReplay": "Walk-forward/Replay",
      "shell.nav.verdictsBrier": "Вердикты+Brier",
      "shell.nav.reviews": "Разборы",
      "shell.nav.calibration": "Калибровка entry_score",
      "shell.nav.journal": "ЖУРНАЛ",
      "shell.nav.plans": "Планы",
      "shell.nav.closed": "Закрытые",
      "shell.nav.export": "Экспорт",
      "shell.nav.system": "СИСТЕМА",
      "shell.nav.capital": "Капитал и риск",
      "shell.nav.alerts": "Алерты",
      "shell.nav.sources": "Источники и health",
      "shell.nav.faq": "FAQ",
      "shell.nav.soon": "скоро",
      "shell.pill": "{n} мест · research/demo",
      "shell.clock": "UTC {hm} · {session}",
      "shell.theme.aria": "Тема оформления",
      "shell.theme.oxide": "тема: оксид",
      "shell.theme.fable": "тема: fable",
      "shell.crumbs.aria": "Хлебные крошки",
      "shell.page.overview": "Решение",
      "shell.page.screen": "Скринер",
      "shell.page.chart": "График",
      "shell.page.reviews": "Разборы",
      "shell.page.faq": "Справка",
      "shell.status.aria": "Статус данных",
      "shell.status.fresh": "свежесть",
      "shell.status.source": "источник",
      "shell.status.subst": "замещено",
      "shell.status.nosrc": "без источника",
      "shell.status.server": "сервер",
      "shell.status.ok": "ok",
      "shell.status.stale": "stale",
      "shell.status.unknown": "нет данных",
      "shell.status.error": "health недоступен",
      "shell.status.ageMin": "{n} мин",

      "screen.title": "СКРИНЕР // ОКСИД",
      "screen.sub": "10 инструментов · сортировка по клику",
      "screen.back": "← Деск",
      "screen.search": "поиск…",
      "screen.tab.overview": "ОБЗОР",
      "screen.tab.signals": "СИГНАЛЫ",
      "screen.tab.strong": "СИЛЬНЫЕ",
      "screen.tab.weak": "СЛАБЫЕ",
      "screen.tab.vol": "ВОЛАТИЛЬНЫЕ",
      "screen.class.all": "ВСЕ",
      "screen.class.fx": "FX",
      "screen.class.jpy": "JPY",
      "screen.class.metal": "МЕТАЛЛ",
      "screen.class.index": "ИНДЕКС",
      "screen.class.crypto": "КРИПТА",
      "screen.th.symbol": "ИНСТРУМЕНТ",
      "screen.th.price": "ЦЕНА",
      "screen.th.chg": "Δ24Ч",
      "screen.th.atr": "ATR%",
      "screen.th.vs": "VS РЫНОК",
      "screen.th.trend": "ТРЕНД",
      "screen.th.signal": "СИГНАЛ",
      "screen.th.entry": "ВХОД",
      "screen.th.rr": "R:R",
      "screen.th.lot": "ЛОТ",
      "screen.th.spark": "7 ДНЕЙ",
      "screen.empty": "Ничего не подходит под фильтр",
      "screen.count": "{n} из {total}",
      "screen.loading": "считаю метрики…",
      "screen.updated": "обновлено {t}",
      "screen.error": "ошибка: {msg}",
      "screen.riskNote": "лот из депозита ${equity} и риска {risk}%",
      "screen.strip.title": "Инструменты",
      "screen.strip.aria": "Лента инструментов",
      "strip.hint": "48 H1 · Δ24Ч",
      "strip.empty": "нет данных",
      "screen.badge.holdoutOk": "HOLDOUT OK",
      "screen.badge.overfitted": "ПЕРЕОБУЧЕН",
      "screen.badge.noData": "НЕТ ДАННЫХ",
      "trend.up": "↑ растёт",
      "trend.down": "↓ падает",
      "trend.flat": "→ боком",

      "v2.journal.close": "Закрыть",
      "v2.journal.closePrompt": "Цена выхода по {sym}:",
      "v2.journal.badPrice": "Не понял цену",
      "v2.journal.status.closed": "закрыт",
      "v2.journal.metaClosed": "{at} · вход {entry} · выход {exit} · {lots} лот · R {r} · {pnl} $",
      "v2.stats.title": "Статистика журнала",
      "v2.stats.closed": "закрыто",
      "v2.stats.win": "прибыльных",
      "v2.stats.avgR": "средний R",
      "v2.stats.pf": "профит-фактор",
      "v2.stats.pnl": "итог $",
      "v2.stats.empty": "Закрой первую сделку — появится статистика.",

      "v2.pf.title": "Портфель по закрытым сделкам",
      "v2.pf.note": "Только закрытые сделки журнала: открытые позиции не входят. Кривая — накопленный P&L в $, каждая точка — одна сделка.",
      "v2.pf.hint": "Это факт закрытых сделок из журнала, не бэктест и не гарантия результата. Точка кривой кликабельна.",
      "v2.pf.empty": "Нет закрытых сделок — портфель не строится, числа не выдумываются.",
      "v2.pf.closed": "закрыто",
      "v2.pf.win": "прибыльных",
      "v2.pf.avgR": "средний R",
      "v2.pf.pf": "профит-фактор",
      "v2.pf.pnl": "итог $",
      "v2.pf.maxdd": "макс. просадка $",
      "v2.pf.pick": "Нажми точку на кривой, чтобы увидеть сделку.",
      "v2.pf.chartAria": "Кривая накопленного P&L по закрытым сделкам",
      "v2.pf.ptAria": "Сделка {n}: {sym}, P&L {pnl} $",
      "v2.pf.detail": "сделка #{n} · {sym} · {side} · {at} UTC · P&L {pnl} $ · R {r}",

      "v2.alerts.title": "Уведомления в Telegram",
      "v2.alerts.empty": "Пусто. Предупреждение приходит за пару минут до закрытия H1, следом — точный вход или отбой.",
      "v2.alerts.dry": "режим журнала: на телефон не уходит",
      "v2.alerts.live": "отправка включена",
      "v2.alerts.next": "следующее закрытие H1: {t} UTC · через {m} мин",
      "v2.alerts.kind.pre": "готовность",
      "v2.alerts.kind.go": "вход",
      "v2.alerts.kind.cancel": "отбой",

      "desk.real": "● РЕАЛЬНЫЙ РЫНОК",
      "desk.refresh": "Обновить",
      "desk.report": "Отчёт HTML",
      "desk.classic": "Классика",
      "desk.nav.desk": "ДЕСК",
      "desk.nav.archive": "АРХИВ ПРОГНОЗОВ",
      "desk.nav.classic": "КЛАССИКА",
      "desk.nav.reviews": "РАЗБОРЫ",
      "desk.nav.faq": "СПРАВКА",
      "desk.intro.title": "Что это такое",
      "desk.intro.body": "Живой терминал: смотрит на 10 инструментов и говорит, куда сейчас можно войти, а куда нельзя. Ничего не обещает — показывает цену входа, цену отмены и цель.",
      "desk.intro.modes": "Нажми на инструмент — откроется большой график. Сверху переключатель: <b>Просто</b> — только решение и график, <b>Детально</b> — все цифры и обоснования.",
      "desk.book.title": "Инструменты",
      "desk.book.hint": "· клик → график",
      "desk.entry.title": "Куда открываться",
      "desk.chart.title": "Свечи H1",
      "desk.chart.all": "Все уровни",
      "desk.chart.onlyEntry": "Только вход",
      "desk.chart.arrowDetail": "Стрелка = где и когда сработало бы правило входа. Цвет = размер позиции: красный 25% → жёлтый 60% → зелёный 100%.",
      "desk.chart.arrowSimple": "Зелёная линия — где входить, красная — где отменять, голубая — цель. Стрелка — момент входа.",
      "desk.predict.title": "Прогноз",
      "desk.archive.title": "Архив предиктов",
      "desk.archive.real": "реальные исходы",
      "desk.archive.search": "поиск…",
      "desk.th.time": "время",
      "desk.th.symbol": "символ",
      "desk.th.uds": "u/d/s",
      "desk.th.zone": "зона",
      "desk.th.outcome": "исход",
      "desk.th.brier": "Brier",
      "desk.legacy.title": "Классический дашборд",

      "chart.back": "← Деск",
      "chart.reviews": "Все разборы",
      "chart.legend.entry": "вход / цель",
      "chart.legend.stop": "стоп / шорт-зона",
      "chart.legend.zone": "зона разворота",
      "chart.legend.price": "текущая цена / равновесие",
      "chart.legend.arrows": "▲▼ — сработавшие входы (АРХИВ = живой журнал, РЕПЛЕЙ = симуляция)",
      "chart.legend.projections": "УСЛ — условный вход (не ордер)",
      "chart.legend.howto": "как читать EMA / SHORT / LONG ↗",
      "chart.simpleNote": "Зелёная линия — где входить, красная — где отменять, жёлтая — зона разворота, голубая — текущая цена. Стрелки — входы, которые уже сработали. Полые метки УСЛ — условные сценарии, они ещё не сработали.",
      "chart.proj.title": "Условные сценарии (УСЛ)",
      "chart.proj.note": "Взгляд вперёд: не сработавший сигнал и не ордер. УСЛ — уровень, где сценарий станет входом.",
      "chart.proj.none": "Для этого снимка условных сценариев нет.",
      "chart.ind.title": "Индикатор входа",
      "chart.ind.note": "Скор — сходимость сигналов, не вероятность. Сначала демо и риск ≤ 0.5–2% на сделку.",
      "chart.ind.none": "Индикатор пока без данных.",
      "chart.ind.score": "сходимость",
      "chart.ind.side": "сторона / сигнал / тир",
      "chart.ind.plan": "где входить (условно)",
      "chart.ind.trigger": "триггер",
      "chart.ind.conditional": "условный сценарий, не ордер",
      "chart.ind.actionable": "сигнал движка, гейты пройдены",
      "chart.ind.noPlan": "геометрии входа нет — ждать зону",
      "chart.ind.why": "почему такой скор",
      "chart.ind.gates": "гейты входа",
      "chart.ind.missing": "не пройдено",
      "chart.ind.news": "новости и события",
      "chart.ind.history": "история и честность",
      "chart.ind.eventNone": "ближайших событий нет",
      "chart.ind.eventSoon": "событие «{title}» через {n} мин",
      "chart.ind.eventPast": "было событие «{title}»",
      "chart.ind.holdoutOk": "холдаут пройден",
      "chart.ind.holdoutFail": "холдаут не пройден",
      "chart.ind.costsMeasured": "издержки измерены",
      "chart.ind.costsAssumption": "издержки — оценка (assumption)",
      "chart.ind.comp.trend": "тренды W1/D1/H4/H1",
      "chart.ind.comp.validation": "холдаут-валидация",
      "chart.ind.comp.engine": "сигнал движка + RR",
      "chart.ind.comp.proximity": "близость зоны",
      "chart.ind.comp.timing": "сессия и вето",
      "chart.ind.comp.context": "контекст: новости/сентимент/RSI",
      "chart.ind.gate.side": "направление есть",
      "chart.ind.gate.direction": "сторона совпадает с трендом",
      "chart.ind.gate.holdout": "холдаут",
      "chart.ind.gate.engine": "сигнал движка",
      "chart.ind.gate.geometry": "геометрия RR≥1",
      "chart.ind.gate.tier_a": "тир A",
      "chart.ind.gate.kill_zone": "активная сессия",
      "chart.ind.gate.no_veto": "без новостного вето",
      "chart.ind.gate.near_zone": "зона ≤1 ATR",
      "chart.ind.gate.no_imminent_event": "нет события в ближайший час",
      "chart.hist.title": "Архив прогнозов по инструменту",
      "chart.hist.date": "дата",
      "chart.hist.verdict": "вердикт",
      "chart.hist.fact": "факт",
      "chart.hist.result": "итог",
      "chart.why.title": "Почему такой прогноз",
      "chart.outcome.title": "Что вышло",
      "chart.review.title": "Разбор: почему не сработало и где были деньги",
      "chart.zones.title": "Зоны разворота",
      "chart.events.title": "События на графике",
      "chart.events.empty": "Событий нет",
      "chart.events.seat": "место",
      "chart.events.kind": "тип",
      "chart.events.time": "UTC",
      "chart.events.text": "текст",
      "chart.events.source.alert": "алерт",
      "chart.events.source.desk": "событие деска",
      "chart.events.source.entry": "архив",
      "chart.events.popoverAria": "Детали события",
      "chart.loading": "загрузка…"
    },

    en: {
      "loading": "loading…",
      "brand": "OXIDE",
      "mode.simple": "Simple",
      "mode.detail": "Detailed",
      "mode.aria": "Display mode",
      "lang.aria": "Interface language",

      "v2.title": "OXIDE // decision",
      "v2.decision": "decision",
      "v2.fresh": "freshness",
      "v2.session": "session",
      "v2.tab.plan": "PLAN",
      "v2.tab.journal": "JOURNAL",
      "v2.tab.deep": "DEEPER",
      "v2.tab.settings": "SETTINGS",
      "v2.hero.initial": "…",
      "v2.hero.reading": "reading snapshot",
      "v2.plan.title": "What to do now",
      "v2.proj.title": "Conditional scenarios (УСЛ)",
      "v2.proj.hint": "Forward-looking: not a fired signal and not an order. УСЛ marks the level where a scenario becomes an entry.",
      "v2.proj.empty": "No conditional scenarios in the latest snapshot.",
      "v2.proj.long": "long",
      "v2.proj.short": "short",
      "v2.proj.observe": "observe",
      "v2.feeds.ok": "feeds ok",
      "v2.feeds.bad": "feeds: {n} issues",
      "v2.help.side": "SHORT — downside scenario, LONG — upside; a label is not an order. See /faq#ema",
      "v2.ind.title": "Entry indicator",
      "v2.ind.hint": "Score 0–100 is a heuristic confluence of trend, holdout, engine signal, zone proximity, session and news. Not a win probability and not an order: no verified net edge, costs are assumption. Start on demo and risk ≤ 0.5–2% per trade.",
      "v2.ind.empty": "No indicator data.",
      "v2.ind.action.entry": "ENTRY",
      "v2.ind.action.watch": "WATCH ZONE",
      "v2.ind.action.observe": "OBSERVE",
      "v2.ind.action.none": "NO DIRECTION",
      "v2.ind.planLine": "plan: {trigger} · SL {sl} · TP {tp} · RR 1:{rr}",
      "v2.ind.conditional": "conditional, not an order",
      "v2.ind.scoreShort": "score {score}/100",
      "v2.ind.verified": "edge verified",
      "v2.ind.unverified": "edge unverified",
      "v2.ind.event": "event: {title} · in {mins} min · range {range} · {src}, n={n}",
      "v2.journal.title": "Plan journal",
      "v2.journal.export": "Export JSON",
      "v2.journal.import": "Import JSON",
      "v2.journal.importBad": "The file does not look like a journal",
      "v2.journal.setup": "setup {setup}",
      "v2.journal.addons": "add-ons: planned {planned} · actual {actual}",
      "v2.journal.addonPlus": "+ add-on",
      "v2.journal.addonMinus": "− add-on",
      "v2.journal.clear": "Clear",
      "v2.journal.hint": "The journal syncs with the server and is available from your phone. Export/import uses JSON.",
      "v2.settings.title": "Equity and risk",
      "v2.settings.equity": "equity, $",
      "v2.settings.risk": "risk per trade, %",
      "v2.settings.hint": "Lot size = risk in dollars / stop distance. Rounded down to 0.01 — better undersized than oversized.",
      "v2.rules.title": "What counts as “go”",
      "v2.rules.body": "Engine signal present · rule validated on fresh data · no news veto · entry level set. Everything else is shown as “wait” with a concrete condition.",
      "v2.deep.calibration": "Calibration",
      "v2.calibration.title": "Predictor calibration · closed H1 bars",
      "v2.calibration.note": "Brier across the three scenario classes, hit-rate by conviction 1–5, reliability “stated probability → fact”, and the event driver separately from base. Live archive and walk-forward replay are counted separately. Samples under 10 are marked “low data” — this is a collection pot, not a conclusion. Thresholds are not retuned retroactively.",

      "session.london": "London",
      "session.london_ny": "London × New York",
      "session.newyork": "New York",
      "session.late": "late, thin",
      "session.asia": "Asia",

      "fresh.unknown": "snapshot ?",
      "fresh.min": "snapshot {n} min",
      "fresh.hour": "snapshot {n} h",
      "fresh.day": "snapshot {n} d",

      "v2.hero.can": "Can enter: {list}",
      "v2.hero.none": "Nothing to enter right now",
      "v2.hero.canWhy": "Position sized for ${equity} equity and {risk}% risk per trade.",
      "v2.hero.waitWhy": "{n} instruments have direction, but entry conditions are not met. See what we wait for.",
      "v2.hero.noDir": "No instrument has a direction. Waiting is also a decision.",

      "v2.card.entry": "entry {entry} · cancel {stop} · target {target}",
      "v2.card.condEntry": "conditional plan (not a signal): entry {entry} · stop {stop} · target {target}",
      "v2.card.proj": "УСЛ {level} · {side} · conditional, not an order",
      "v2.card.waitAbove": "wait for H1 close above {level}",
      "v2.card.waitBelow": "wait for H1 close below {level}",
      "v2.card.noLevel": "entry level not set — waiting for a signal",
      "v2.card.skip": "skip — no data for a plan",
      "v2.card.minLot": "minimum lot 0.01: risk exceeds the limit; this is not a position size",
      "v2.card.minLotDeposit": "lot 0.01* exceeds risk {risk}%: deposit ~${deposit} needed · not a position size",
      "tag.long": "LONG",
      "tag.short": "SHORT",
      "tag.wait": "WAIT",
      "v2.kv.lot": "lot",
      "v2.kv.risk": "risk $",
      "v2.kv.reward": "target $",
      "v2.kv.rr": "R:R",
      "v2.kv.dist": "to entry",
      "v2.kv.contract": "contract",
      "v2.card.add": "Add to journal",

      "v2.journal.count": "{n} records",
      "v2.journal.empty": "Empty so far. Record a plan from the “Plan” tab — that is the statistics you are missing.",
      "v2.journal.meta": "{at} · entry {entry} · stop {stop} · target {target} · {lots} lot · {status}",
      "v2.journal.delete": "Delete",
      "v2.journal.confirm": "Delete all journal records?",
      "v2.journal.status.open": "open",

      "v2.status.snapshot": "snapshot {at} UTC · {n} instruments",
      "v2.error": "error: {msg}",

      "v2.tab.screen": "SCREENER",
      "nav.screen": "SCREENER",
      "nav.classic": "CLASSIC",

      "shell.menu": "MENU",
      "shell.menu.aria": "Section navigation",
      "shell.nav.overview": "OVERVIEW",
      "shell.nav.market": "MARKET",
      "shell.nav.screen": "Screener",
      "shell.nav.chart": "Chart",
      "shell.nav.zonesMap": "Zones map",
      "shell.nav.zones": "ZONES",
      "shell.nav.reversals": "Reversals",
      "shell.nav.breakouts": "Breakouts (train/test)",
      "shell.nav.agents": "AGENTS",
      "shell.nav.seats": "Seat council",
      "shell.nav.pipeline": "Pipeline E3",
      "shell.nav.llmReview": "Bull/Bear/Judge",
      "shell.nav.oracle": "Oracle",
      "shell.nav.validation": "VALIDATION",
      "shell.nav.devOosHoldout": "DEV→OOS→HOLDOUT",
      "shell.nav.wfReplay": "Walk-forward/Replay",
      "shell.nav.verdictsBrier": "Verdicts+Brier",
      "shell.nav.reviews": "Reviews",
      "shell.nav.calibration": "entry_score calibration",
      "shell.nav.journal": "JOURNAL",
      "shell.nav.plans": "Plans",
      "shell.nav.closed": "Closed",
      "shell.nav.export": "Export",
      "shell.nav.system": "SYSTEM",
      "shell.nav.capital": "Capital and risk",
      "shell.nav.alerts": "Alerts",
      "shell.nav.sources": "Sources and health",
      "shell.nav.faq": "FAQ",
      "shell.nav.soon": "soon",
      "shell.pill": "{n} seats · research/demo",
      "shell.clock": "UTC {hm} · {session}",
      "shell.theme.aria": "Theme",
      "shell.theme.oxide": "theme: oxide",
      "shell.theme.fable": "theme: fable",
      "shell.crumbs.aria": "Breadcrumbs",
      "shell.page.overview": "Decision",
      "shell.page.screen": "Screener",
      "shell.page.chart": "Chart",
      "shell.page.reviews": "Reviews",
      "shell.page.faq": "Help",
      "shell.status.aria": "Data status",
      "shell.status.fresh": "freshness",
      "shell.status.source": "source",
      "shell.status.subst": "substituted",
      "shell.status.nosrc": "no source",
      "shell.status.server": "server",
      "shell.status.ok": "ok",
      "shell.status.stale": "stale",
      "shell.status.unknown": "no data",
      "shell.status.error": "health unavailable",
      "shell.status.ageMin": "{n} min",

      "screen.title": "SCREENER // OXIDE",
      "screen.sub": "10 instruments · tap a header to sort",
      "screen.back": "← Desk",
      "screen.search": "search…",
      "screen.tab.overview": "OVERVIEW",
      "screen.tab.signals": "SIGNALS",
      "screen.tab.strong": "STRONG",
      "screen.tab.weak": "WEAK",
      "screen.tab.vol": "VOLATILE",
      "screen.class.all": "ALL",
      "screen.class.fx": "FX",
      "screen.class.jpy": "JPY",
      "screen.class.metal": "METAL",
      "screen.class.index": "INDEX",
      "screen.class.crypto": "CRYPTO",
      "screen.th.symbol": "INSTRUMENT",
      "screen.th.price": "PRICE",
      "screen.th.chg": "Δ24H",
      "screen.th.atr": "ATR%",
      "screen.th.vs": "VS MARKET",
      "screen.th.trend": "TREND",
      "screen.th.signal": "SIGNAL",
      "screen.th.entry": "ENTRY",
      "screen.th.rr": "R:R",
      "screen.th.lot": "LOT",
      "screen.th.spark": "7 DAYS",
      "screen.empty": "Nothing matches the filter",
      "screen.count": "{n} of {total}",
      "screen.loading": "computing metrics…",
      "screen.updated": "updated {t}",
      "screen.error": "error: {msg}",
      "screen.riskNote": "lot from ${equity} equity and {risk}% risk",
      "screen.strip.title": "Instruments",
      "screen.strip.aria": "Instrument strip",
      "strip.hint": "48 H1 · Δ24H",
      "strip.empty": "no data",
      "screen.badge.holdoutOk": "HOLDOUT OK",
      "screen.badge.overfitted": "OVERFIT",
      "screen.badge.noData": "NO DATA",
      "trend.up": "↑ rising",
      "trend.down": "↓ falling",
      "trend.flat": "→ flat",

      "v2.journal.close": "Close",
      "v2.journal.closePrompt": "Exit price for {sym}:",
      "v2.journal.badPrice": "Could not parse the price",
      "v2.journal.status.closed": "closed",
      "v2.journal.metaClosed": "{at} · entry {entry} · exit {exit} · {lots} lot · R {r} · {pnl} $",
      "v2.stats.title": "Journal stats",
      "v2.stats.closed": "closed",
      "v2.stats.win": "wins",
      "v2.stats.avgR": "avg R",
      "v2.stats.pf": "profit factor",
      "v2.stats.pnl": "total $",
      "v2.stats.empty": "Close the first trade to see stats.",

      "v2.pf.title": "Portfolio from closed trades",
      "v2.pf.note": "Closed journal trades only: open positions are excluded. The curve is cumulative P&L in $, each point is one trade.",
      "v2.pf.hint": "This is closed journal fact, not a backtest or a guarantee. Curve points are clickable.",
      "v2.pf.empty": "No closed trades — no portfolio is built and no numbers are invented.",
      "v2.pf.closed": "closed",
      "v2.pf.win": "wins",
      "v2.pf.avgR": "avg R",
      "v2.pf.pf": "profit factor",
      "v2.pf.pnl": "total $",
      "v2.pf.maxdd": "max drawdown $",
      "v2.pf.pick": "Click a curve point to inspect the trade.",
      "v2.pf.chartAria": "Cumulative P&L curve over closed trades",
      "v2.pf.ptAria": "Trade {n}: {sym}, P&L {pnl} $",
      "v2.pf.detail": "trade #{n} · {sym} · {side} · {at} UTC · P&L {pnl} $ · R {r}",

      "v2.alerts.title": "Telegram notifications",
      "v2.alerts.empty": "Empty. A heads-up arrives a couple of minutes before the H1 close, then the exact entry or a cancellation.",
      "v2.alerts.dry": "log only: nothing reaches the phone",
      "v2.alerts.live": "sending is on",
      "v2.alerts.next": "next H1 close: {t} UTC · in {m} min",
      "v2.alerts.kind.pre": "heads-up",
      "v2.alerts.kind.go": "entry",
      "v2.alerts.kind.cancel": "cancelled",

      "desk.real": "● REAL MARKET",
      "desk.refresh": "Refresh",
      "desk.report": "HTML report",
      "desk.classic": "Classic",
      "desk.nav.desk": "DESK",
      "desk.nav.archive": "FORECAST ARCHIVE",
      "desk.nav.classic": "CLASSIC",
      "desk.nav.reviews": "REVIEWS",
      "desk.nav.faq": "HELP",
      "desk.intro.title": "What this is",
      "desk.intro.body": "A live terminal: watches 10 instruments and says where you can enter now and where you cannot. It promises nothing — it shows entry, cancellation and target prices.",
      "desk.intro.modes": "Tap an instrument to open a full chart. The switch on top: <b>Simple</b> — only the decision and chart, <b>Detailed</b> — every number and rationale.",
      "desk.book.title": "Instruments",
      "desk.book.hint": "· tap → chart",
      "desk.entry.title": "Where to enter",
      "desk.chart.title": "H1 candles",
      "desk.chart.all": "All levels",
      "desk.chart.onlyEntry": "Entry only",
      "desk.chart.arrowDetail": "Arrow = where and when the entry rule would fire. Color = position size: red 25% → yellow 60% → green 100%.",
      "desk.chart.arrowSimple": "Green line — entry, red — cancellation, blue — target. Arrow — entry moment.",
      "desk.predict.title": "Forecast",
      "desk.archive.title": "Forecast archive",
      "desk.archive.real": "actual outcomes",
      "desk.archive.search": "search…",
      "desk.th.time": "time",
      "desk.th.symbol": "symbol",
      "desk.th.uds": "u/d/s",
      "desk.th.zone": "zone",
      "desk.th.outcome": "outcome",
      "desk.th.brier": "Brier",
      "desk.legacy.title": "Classic dashboard",

      "chart.back": "← Desk",
      "chart.reviews": "All reviews",
      "chart.legend.entry": "entry / target",
      "chart.legend.stop": "stop / short zone",
      "chart.legend.zone": "reversal zone",
      "chart.legend.price": "current price / equilibrium",
      "chart.legend.arrows": "▲▼ — fired entries (АРХИВ = live journal, РЕПЛЕЙ = walk-forward simulation)",
      "chart.legend.projections": "УСЛ — conditional entry (not an order)",
      "chart.legend.howto": "how to read EMA / SHORT / LONG ↗",
      "chart.simpleNote": "Green line — entry, red — cancellation, yellow — reversal zone, blue — current price. Arrows — entries that already fired. Hollow УСЛ marks — conditional scenarios that have not fired yet.",
      "chart.proj.title": "Conditional scenarios (УСЛ)",
      "chart.proj.note": "Forward-looking: not a fired signal and not an order. УСЛ is the level where a scenario becomes an entry.",
      "chart.proj.none": "No conditional scenarios for this snapshot.",
      "chart.ind.title": "Entry indicator",
      "chart.ind.note": "Score is signal confluence, not probability. Start on demo and risk ≤ 0.5–2% per trade.",
      "chart.ind.none": "No indicator data yet.",
      "chart.ind.score": "confluence",
      "chart.ind.side": "side / signal / tier",
      "chart.ind.plan": "where to enter (conditional)",
      "chart.ind.trigger": "trigger",
      "chart.ind.conditional": "conditional scenario, not an order",
      "chart.ind.actionable": "engine signal, gates passed",
      "chart.ind.noPlan": "no entry geometry — wait for the zone",
      "chart.ind.why": "why this score",
      "chart.ind.gates": "entry gates",
      "chart.ind.missing": "not passed",
      "chart.ind.news": "news and events",
      "chart.ind.history": "history and honesty",
      "chart.ind.eventNone": "no upcoming events",
      "chart.ind.eventSoon": "event \"{title}\" in {n} min",
      "chart.ind.eventPast": "past event \"{title}\"",
      "chart.ind.holdoutOk": "holdout passed",
      "chart.ind.holdoutFail": "holdout failed",
      "chart.ind.costsMeasured": "costs measured",
      "chart.ind.costsAssumption": "costs are assumption only",
      "chart.ind.comp.trend": "trends W1/D1/H4/H1",
      "chart.ind.comp.validation": "holdout validation",
      "chart.ind.comp.engine": "engine signal + RR",
      "chart.ind.comp.proximity": "zone proximity",
      "chart.ind.comp.timing": "session and veto",
      "chart.ind.comp.context": "context: news/sentiment/RSI",
      "chart.ind.gate.side": "direction exists",
      "chart.ind.gate.direction": "side matches trend",
      "chart.ind.gate.holdout": "holdout",
      "chart.ind.gate.engine": "engine signal",
      "chart.ind.gate.geometry": "geometry RR≥1",
      "chart.ind.gate.tier_a": "tier A",
      "chart.ind.gate.kill_zone": "active session",
      "chart.ind.gate.no_veto": "no news veto",
      "chart.ind.gate.near_zone": "zone ≤1 ATR",
      "chart.ind.gate.no_imminent_event": "no event in the next hour",
      "chart.hist.title": "Forecast archive for this instrument",
      "chart.hist.date": "date",
      "chart.hist.verdict": "verdict",
      "chart.hist.fact": "fact",
      "chart.hist.result": "result",
      "chart.why.title": "Why this forecast",
      "chart.outcome.title": "What happened",
      "chart.review.title": "Review: why it failed and where the money was",
      "chart.zones.title": "Reversal zones",
      "chart.events.title": "Chart events",
      "chart.events.empty": "No events",
      "chart.events.seat": "seat",
      "chart.events.kind": "kind",
      "chart.events.time": "UTC",
      "chart.events.text": "text",
      "chart.events.source.alert": "alert",
      "chart.events.source.desk": "desk event",
      "chart.events.source.entry": "archive",
      "chart.events.popoverAria": "Event details",
      "chart.loading": "loading…"
    }
  };

  var qs = new URLSearchParams(location.search).get("lang");
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  var lang = LANGS.indexOf(qs) >= 0 ? qs : (LANGS.indexOf(saved) >= 0 ? saved : "ru");

  function t(key, vars) {
    var s = (DICT[lang] && DICT[lang][key]);
    if (s === undefined) s = DICT.ru[key];
    if (s === undefined) s = key;
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        s = s.split("{" + k + "}").join(String(vars[k]));
      });
    }
    return s;
  }

  function translateAttrs(root) {
    root.querySelectorAll("[data-i18n]").forEach(function (el) {
      el.textContent = t(el.dataset.i18n);
    });
    root.querySelectorAll("[data-i18n-html]").forEach(function (el) {
      el.innerHTML = t(el.dataset.i18nHtml);
    });
    root.querySelectorAll("[data-i18n-placeholder]").forEach(function (el) {
      el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
    });
    root.querySelectorAll("[data-i18n-title]").forEach(function (el) {
      el.setAttribute("title", t(el.dataset.i18nTitle));
    });
    root.querySelectorAll("[data-i18n-aria]").forEach(function (el) {
      el.setAttribute("aria-label", t(el.dataset.i18nAria));
    });
    var ttl = root.querySelector("title[data-i18n]");
    if (ttl) document.title = t(ttl.dataset.i18n);
  }

  function updateToggle() {
    var box = document.getElementById("ldLangToggle");
    if (!box) return;
    box.querySelectorAll("button").forEach(function (b) {
      var on = b.dataset.lang === lang;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  function apply() {
    document.documentElement.setAttribute("data-lang", lang);
    document.documentElement.lang = lang;
    translateAttrs(document);
    updateToggle();
    document.dispatchEvent(new CustomEvent("ld:lang", { detail: { lang: lang } }));
  }

  function setLang(next) {
    if (LANGS.indexOf(next) < 0 || next === lang) return;
    lang = next;
    try { localStorage.setItem(KEY, lang); } catch (e) {}
    apply();
  }

  document.documentElement.setAttribute("data-lang", lang);
  document.documentElement.lang = lang;

  var CSS = [
    '#ldLangToggle{display:inline-flex;gap:0;border:1px solid var(--line,#1d3038);',
    'border-radius:999px;overflow:hidden;background:var(--surface,#0e161a)}',
    '#ldLangToggle button{border:0;border-radius:0;padding:5px 10px;font-size:11px;',
    'font-weight:700;letter-spacing:.06em;background:transparent;color:var(--mut,#9fb3b8);cursor:pointer}',
    '#ldLangToggle button.on{background:var(--acc,#ffb703);color:#1a1200}'
  ].join("");

  function inject() {
    var st = document.createElement("style");
    st.textContent = CSS;
    document.head.appendChild(st);
    if (document.getElementById("ldLangToggle")) { apply(); return; }
    var host = document.querySelector("header") || document.body;
    var box = document.createElement("div");
    box.id = "ldLangToggle";
    box.setAttribute("role", "group");
    box.innerHTML = '<button data-lang="ru" type="button">RU</button>' +
                    '<button data-lang="en" type="button">EN</button>';
    box.querySelectorAll("button").forEach(function (x) {
      x.onclick = function () { setLang(x.dataset.lang); };
    });
    host.appendChild(box);
    box.setAttribute("data-i18n-aria", "lang.aria");
    box.setAttribute("aria-label", t("lang.aria"));
    updateToggle();
    apply();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", inject);
  } else {
    inject();
  }

  document.addEventListener("keydown", function (e) {
    if (e.key === "l" && !e.ctrlKey && !e.metaKey && !e.altKey &&
        !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
      setLang(lang === "ru" ? "en" : "ru");
    }
  });

  window.LD_I18N = {
    get lang() { return lang; },
    t: t,
    setLang: setLang,
    apply: apply,
    dict: DICT
  };
})();
