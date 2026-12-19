# -*- coding: utf-8 -*-
"""thesis.py — «куда смотреть» по каждому инструменту, из всех доступных данных.

Один вызов -> по каждому символу из YAHOO_SYMBOLS (ВСЕ, без исключений):
  * направление (long / short / нет согласованности) и почему;
  * уровни: зона ликвидности, вход, SL, TP, ближайшее сопротивление/поддержка;
  * когда:.kill-zone по UTC и календарное вето;
  * контрарианский сентимент розницы (FXSSI) и новостной фон;
  * качество данных этого символа (свежесть, покрытие бэктестом, дырки метода).

Это НЕ торговый движок. Вход и SL/TP по-прежнему считает
strategy_signal.signal_from_features — здесь она вызывается теми же фичами,
чтобы UI не имел собственной версии правды. Направление здесь — агрегация
уже посчитанных трендов МТФ, а не новый порог и не новый фильтр.

Цены берутся через Yahoo напрямую: ~8 запросов на символ, 6 символов = 48.
TwelveData лимитирован 8 запр/мин и 800/день, а страница может перезагружаться
часто, поэтому тезис не трогает платный бюджет и кэшируется на диск.

Исключение, без которого страница мёртвая: Yahoo банит по IP. Было измерено —
TCP-handshake до query1/query2 уходит в таймаут, тогда как google, github и
neuroapi отвечают 200. Значит «Yahoo бесплатный» — свойство работающего Yahoo.
Перед тяжёлым прогоном делается один пробник с коротким таймаутом; если Yahoo
неотзывчив, расчёт идёт через цепочку провайдеров (TwelveData -> Finnhub) с
троттлером на 8 запр/мин, и источник честно указывается в ответе.
"""
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
CACHE_FILE = HERE / "var" / "thesis_cache.json"
CACHE_TTL = 900        # 15 минут: общий срез
CACHE_TTL_LONG = 5400  # 90 минут: отдельный символ переживает провал остальных

# Порядок и состав инструментов — из движка, ничего не отсекаем.
from liquidity_desk.trading.strategy import (YAHOO_SYMBOLS, SYMBOL_PARAMS, fetch_candles_yahoo,  # noqa: E402
                      in_kill_zone, analyze_symbol, fetch_candles, HEADERS)

import requests  # noqa: E402


# ── выбор источника цен ──────────────────────────────────────────────────────
# Пробник, а не угадывание: без него прогон на мёртвом Yahoo тратит минуты на
# таймауты (12 с × 2 хоста × 2 попытки на каждый из 48 запросов) и отдаёт ноль
# живых символов.
YAHOO_PROBE_TTL = 600          # 10 минут не трогать сеть повторно
TD_MIN_GAP = 8.0               # TwelveData: 8 запросов/мин = не чаще 8 с
_probe = {"alive": None, "at": 0.0, "err": None}
_td_slot = {"at": 0.0}
_td_lock = __import__("threading").Lock()


def yahoo_alive() -> bool:
    """Жив ли Yahoo прямо сейчас — один короткий запрос, ответ запоминается."""
    if _probe["alive"] is not None and time.time() - _probe["at"] < YAHOO_PROBE_TTL:
        return bool(_probe["alive"])
    alive, err = False, None
    try:
        r = requests.get(
            "https://query1.finance.yahoo.com/v8/finance/chart/GBPUSD=X"
            "?interval=1d&range=1mo",
            headers=HEADERS, timeout=6)
        if r.ok:
            alive = bool(((r.json().get("chart") or {}).get("result")))
        else:
            err = f"HTTP {r.status_code}"
    except Exception as exc:
        err = f"{type(exc).__name__}"
    _probe.update(alive=alive, at=time.time(), err=err)
    return alive


def fetch_candles_td(yahoo_symbol: str, interval: str, range_: str):
    """Платная цепочка с троттлером.

    Смысл один: без интервала в 8 с прогон на 48 запросов сжигает минутный
    лимит TwelveData и падает на 429, а половина символов остаётся без данных.
    Слот берётся под локом, поэтому троттлер честен и при параллельных воркерах.
    """
    with _td_lock:
        gap = TD_MIN_GAP - (time.time() - _td_slot["at"])
        if gap > 0:
            time.sleep(gap)
        _td_slot["at"] = time.time()
    return fetch_candles(yahoo_symbol, interval, range_)


# Замещение, которое надо видеть глазами: на Kraken золота нет как спота, там
# токенизированное XAUT. База измерена 24.11.2026: XAUT 3559.8 против спота
# Yahoo GC=F 3571.9, т.е. −0.34%. Для уровня входа это допустимо, для стопа в
# 0.5% — уже заметно, поэтому инструмент помечается как proxy.
PROXY_NOTE = {
    "GC=F": ("цена с Kraken XAUTUSD — токенизированное золото, не спот XAU; "
             "база к споту измерена 24.11.2026: 3559.8 против 3571.9 (−0.34%)"),
}
# Инструментов, которых нет ни на Kraken, ни на Binance, ни на одном бесплатном
# API без ключа. Синтетический кросс (GBPUSD × USDTJPY) сюда сознательно не
# добавлен: для реальной сделки цена, собранная из двух книг и стейблкоина,
# не является ценой инструмента.
NO_SOURCE = {"GBPJPY=X": "Kraken и Binance не листуют GBP/JPY; без ключа источника нет",
             "^GDAXI": "индекс DAX есть только у Yahoo/TwelveData"}


def _kraken_fetch(yahoo_symbol: str, interval: str, range_: str):
    import liquidity_desk.data.providers as providers
    return providers.kraken(yahoo_symbol, interval, range_)


def pick_source():
    """(fetcher, подпись, workers, функция-точность).

    Приоритет: TwelveData (если ключ настоящий) → Yahoo → Kraken. Ключ
    TwelveData может быть заглушкой — проверяем до первого сетевого запроса.
    """
    import liquidity_desk.data.providers as providers
    cfg = providers.load_config()
    td_key = str(cfg.get("twelvedata_key") or "").strip()
    if td_key and not td_key.upper().startswith("YOUR"):
        return (fetch_candles_td,
                "TwelveData (ключ из data_source.json; failover на Yahoo)",
                2, lambda y: "exact")
    if yahoo_alive():
        return (fetch_candles_yahoo,
                "Yahoo Finance (бесплатно, все инструменты снимка, спот-цены)",
                2, lambda y: "exact")
    # Kraken: бесплатно, без ключа, но золото — замещение, и двух инструментов нет
    return (_kraken_fetch,
            "Kraken (Yahoo Finance недоступен по сети; золото — токенизированное "
            "замещение XAUT, GBP/JPY и DAX без источника)",
            3, _fidelity)


def _fidelity(yahoo_symbol: str) -> str:
    import liquidity_desk.data.providers as providers
    return providers.kraken_fidelity(yahoo_symbol)


def fetch_candles_td(yahoo_symbol: str, interval: str, range_: str):
    """Платная цепочка с троттлером — только если ключи настоящие.

    Проверяет конфиг до первого запроса: без ключа TwelveData каждый вызов
    тратит 8 с таймаута и падает, а цепочка уходит в мёртвый Yahoo, где
    12 запросов по 51 с дают пять минут зависания страницы.
    """
    import liquidity_desk.data.providers as providers
    cfg = providers.load_config()
    if cfg.get("_config_error"):
        raise RuntimeError(cfg["_config_error"])
    if not (cfg.get("twelvedata_key") or "").strip() or             str(cfg.get("twelvedata_key")).upper().startswith("YOUR"):
        raise RuntimeError("TwelveData: в data_source.json заглушка вместо ключа")
    with _td_lock:
        gap = TD_MIN_GAP - (time.time() - _td_slot["at"])
        if gap > 0:
            time.sleep(gap)
        _td_slot["at"] = time.time()
    return fetch_candles(yahoo_symbol, interval, range_)


# ── разбор артефактов (единственный владелец этой логики) ───────────────────
def _epoch(iso) -> int | None:
    if not iso:
        return None
    try:
        return int(datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp())
    except Exception:
        return None


def _when(v) -> str:
    """Epoch-секунды или ISO -> человекочитаемое UTC-время. Мусор -> 'нет метки'."""
    if v is None or v == "":
        return "нет метки"
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            return datetime.fromtimestamp(float(v), timezone.utc).strftime("%Y-%m-%d %H:%M")
        return str(v)[:16]
    except Exception:
        return str(v)[:16]


def validation_table() -> dict | None:
    """DEV -> OOS -> HOLDOUT по символам из backtest_grid.json.

    holdout_ok — вердикт протокола, он важнее dev-expectancy: конфиг, не
    прошедший холдаут, переобучен. Сюда не добавляем свои выводы — только
    перекладываем числа из артефакта.
    """
    path = HERE / "reports" / "backtest_grid.json"
    if not path.is_file():
        return None
    try:
        grid = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    out = {}
    for sym, d in ((grid.get("symbols") or {}).items()
                   if isinstance(grid, dict) else []):
        def cell(key):
            c = d.get(key) or {}
            return {"exp": c.get("exp"), "trades": c.get("trades"),
                    "winrate": c.get("winrate"), "maxdd": c.get("maxdd")}
        out[sym] = {
            "dev": cell("best"),
            "oos": cell("best_oos_6m"),
            "holdout": cell("best_holdout_6m"),
            "holdout_ok": d.get("holdout_ok"),
            "generated": grid.get("generated"),
            # секунды, не миллисекунды: поле названо честно, фронт так и читает
            "generated_s": _epoch(grid.get("generated")),
        }
    return out


# ── утилиты кэша ────────────────────────────────────────────────────────────
def _atomic_write(path: Path, blob: str) -> None:
    """Запись через tmp+replace: полубитый JSON на диске раньше тихо ломал
    fxssi_cache.json, и источник затем возвращал None до перезапуска."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(blob)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_cache() -> dict | None:
    if not CACHE_FILE.is_file():
        return None
    try:
        blob = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    if time.time() - float(blob.get("ts", 0)) > CACHE_TTL:
        return None
    return blob.get("data")


def read_good() -> dict:
    """Успешные символы из прошлого прогона, с их возрастом.

    Причина: Yahoo режет 48 параллельных запросов, и прошлый холодный прогон
    дал ноль живых символов, который записался в кэш как «свежий» на 15 минут.
    Страница показывала пустой тезис вместо последних хороших уровней. Здесь
    хранятся только ok=True срезы и каждый со своим сроком.

    Банк — только страховка на случай сбоя свежего сбора, а не подмена ему:
    возраст лежит в ``_ts`` (старые записи могли писать ``ts`` или обёртку
    ``{"data": ...}`` — читаем оба формата).
    """
    if not CACHE_FILE.is_file():
        return {}
    try:
        blob = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    now = time.time()
    for sym, raw in (blob.get("good") or {}).items():
        try:
            rec = dict(raw)
            if isinstance(rec.get("data"), dict):
                rec = dict(rec["data"], _ts=rec.get("_ts", rec.get("ts", 0)))
            stamp = float(rec.get("_ts", rec.get("ts", 0)) or 0)
            if not rec.get("ok") or now - stamp > CACHE_TTL_LONG:
                continue
            rec["_ts"] = stamp
            rec.pop("ts", None)
            out[sym] = rec
        except Exception:
            continue
    return out


def write_cache(data: dict, good: dict) -> None:
    """Пишем и общий срез, и посимвольный банк успешных.

    Полный провал в общий кэш не попадает: иначе одна неудачная минута
    Yahoo превращается в 15 минут пустой страницы.
    """
    try:
        blob = {"ts": time.time(), "data": data, "good": good}
        _atomic_write(CACHE_FILE, json.dumps(blob, ensure_ascii=False))
    except Exception:
        pass  # кэш — не критичный путь


# ── направление из МТФ-трендов ──────────────────────────────────────────────
def _direction(ana: dict) -> dict:
    """Согласованность старших ТФ даёт направление, младший — тайминг.

    Весов и новых порогов нет: берём trend_d1/trend_h4 (ядро), trend_w1 и
    trend_h1 как подтверждение/ослабление уверенности.
    """
    t = {k: ana.get(k) for k in ("trend_w1", "trend_d1", "trend_h4", "trend_h1")}
    d1, h4 = t["trend_d1"], t["trend_h4"]
    reasons, risks = [], []

    if d1 == "bullish" and h4 == "bullish":
        direction = "long"
        reasons.append("D1 и H4 оба бычьи — структура вверх")
    elif d1 == "bearish" and h4 == "bearish":
        direction = "short"
        reasons.append("D1 и H4 оба медвежьи — структура вниз")
    else:
        direction = "none"
        risks.append(f"D1 {d1} против H4 {h4}: старшие таймфреймы в разнобое, "
                     "направления нет")

    if direction == "long":
        if t["trend_w1"] == "bullish":
            reasons.append("W1 подтверждает вверх")
        elif t["trend_w1"] == "bearish":
            risks.append("W1 медвежий — лонг против старшего ТФ, только как откат")
        if t["trend_h1"] == "bearish":
            risks.append("H1 ещё медвежий — цена не развернулась, входить рано")
        else:
            reasons.append("H1 уже развернулся вверх")
    elif direction == "short":
        if t["trend_w1"] == "bearish":
            reasons.append("W1 подтверждает вниз")
        elif t["trend_w1"] == "bullish":
            risks.append("W1 бычий — шорт против старшего ТФ")
        if t["trend_h1"] == "bullish":
            risks.append("H1 ещё бычий — цена не развернулась, входить рано")
        else:
            reasons.append("H1 уже развернулся вниз")

    # уверенность = сколько ТФ согласно, минус конфликты
    agree = sum(1 for v in t.values() if v == ("bullish" if direction == "long"
                                               else "bearish" if direction == "short" else None))
    if direction == "none":
        conviction = 0
    elif agree >= 4:
        conviction = 3
    elif agree == 3:
        conviction = 2
    else:
        conviction = 1

    return {"direction": direction, "conviction": conviction, "agree_tf": agree,
            "trends": t, "reasons": reasons, "risks": risks}


def _levels(ana: dict) -> dict:
    """Уровни из уже посчитанных фич. SL/TP — через signal_from_features,
    тем же вызовом, что и в движке: две конвенции SL в UI не допускаются.
    """
    from liquidity_desk.trading.strategy_signal import signal_from_features
    last = ana.get("last_price")
    params = ana.get("params") or SYMBOL_PARAMS.get(ana.get("symbol", ""))
    sig = signal_from_features(
        last, ana.get("h1_ema200"), ana.get("trend_h4"), ana.get("trend_d1"),
        ana.get("liquidity_pool_below"), ana.get("liquidity_pool_above"),
        ana.get("nearest_support"), ana.get("nearest_resistance"), params,
        w1_trend=ana.get("trend_w1"),
    )
    out = {
        "price": last,
        "engine_signal": sig["signal"],          # buy | sell | neutral | disabled
        "entry": sig["zone_lvl"],
        "sl": sig["sl"],
        "tp": sig["tp"],
        "zone_below": ana.get("liquidity_pool_below"),
        "zone_above": ana.get("liquidity_pool_above"),
        "support": ana.get("nearest_support"),
        "resistance": ana.get("nearest_resistance"),
        "equilibrium": ana.get("equilibrium"),
        "range": ana.get("d1_range"),
        "fib": ana.get("fib"),
        "mtf": ana.get("mtf_levels"),
        "rsi_h1": ana.get("rsi_h1"),
        "atr_h1": ana.get("atr_h1"),
        # контекст для журнала: объёмный срез и ближайшая фигура. Это снимок
        # на момент сигнала — compare потом только с зафиксированным
        "volume_z_d1": ana.get("volume_z_d1"),
        "tline_break": ana.get("tline_break"),
    }
    # расстояние до зон в процентах: знак говорит, выше цена или ниже неё зона
    for key in ("zone_below", "zone_above", "support", "resistance"):
        lvl = out[key]
        if last and lvl:
            out[key + "_pct"] = round((lvl - last) / last * 100, 3)
    return out


def _timing(cal_veto: dict) -> dict:
    kz, name = in_kill_zone()
    return {
        "kill_zone": kz,
        "kill_zone_name": name,
        "utc_hour": datetime.now(timezone.utc).hour,
        "veto": bool(cal_veto.get("veto")),
        "veto_reason": cal_veto.get("reason"),
    }


def _calendar_guards(symbols, currency_map: dict, detail: dict, check_veto) -> tuple[dict, list]:
    """Fail closed when calendar coverage is unknown; empty-success is not error.

    A missing/stale feed cannot be represented as `veto=False`: that would
    silently turn a data outage into permission to trade through an event.
    """
    events = detail.get("events") or []
    status = detail.get("status", "error")
    stale = bool(detail.get("stale"))
    veto, uncovered = {}, []
    for sym in symbols:
        if sym not in currency_map:
            uncovered.append(sym)
            veto[sym] = {"veto": True, "reason": "economic-calendar coverage unknown"}
        elif status != "ok" or stale:
            why = "calendar stale" if stale else "calendar unavailable"
            veto[sym] = {"veto": True, "reason": why}
        elif events:
            veto[sym] = check_veto(sym)
        else:
            # Пустой, но успешно полученный календарь — известное отсутствие
            # high-impact событий, не outage и не вето.
            veto[sym] = {"veto": False, "reason": None}
    return veto, uncovered


# Известные дефекты метода — из CODE_REVIEW.md, каждый с цитатой file:line.
# Они не зависят от конкретного прогона и ничего не отключают: это пометка к
# числу «насколько ему верить», а не запрет на инструмент.
METHOD_CAVEATS = [
    {"id": "forming_bar", "where": "strategy.py:352",
     "text": "цена и все фичи считаются по незакрытой свече. До конца бара уровень "
             "может уехать: вход по сигналу до закрытия не валидирован никем."},
    {"id": "w1_lookahead", "where": "strategy.py:383-388, backtest.py:37-40",
     "text": "недельный фильтр берёт close текущей, ещё не завершённой недели — в "
             "бэктесте это подглядывание в будущее. Здесь W1 считается так же."},
    {"id": "no_costs", "where": "backtest.py:109-134, grid_backtest.py:96-113",
     "text": "в бэктесте нет спреда, комиссии и проскальзывания. Для золота и DAX "
             "это первостепенная величина: реальный R-множитель ниже бумажного."},
    {"id": "feature_mismatch", "where": "backtest.py:26-49 vs strategy.py:347-364",
     "text": "бэктест строит H4/H1-тренды из дневной ресэмпли, живой движок — из "
             "настоящих 4h/1h. Предикат один, фичи разные, поэтому цифры холдаута "
             "описывают не совсем тот трейд, что показан здесь."},
    {"id": "m5_rr_inverted", "where": "m5_sniper.py:93",
     "text": "у шортов M5-снайпера RR посчитан как риск/награда вместо награда/риск. "
             "min_rr=1.5 пропускает только шорты с ожиданием 0.17-0.67R, то есть "
             "худшие. RR в алертах на продажу не доверять."},
    {"id": "ny_open_inverted", "where": "ny_open.py:212-217, :236, :251",
     "text": "подтверждение для buy требует закрытия ниже низа диапазона (медвежий "
             "пробой), после чего выдаётся лонг. Плюс Timestamp-int арифметика падает "
             "на pandas>=2.2, и голый except превращает это в вечный None. NY Open "
             "сейчас либо врёт, либо молчит."},
    {"id": "zone_no_filter", "where": "strategy_registry.py:160-181",
     "text": "зона-стратегия сентинела без трендового фильтра, TP пересчитывается как "
             "entry+-2R от рыночной цены, а не от зоны. Её алерты — не та геометрия, "
             "что валидирована бэктестом."},
    {"id": "consensus_removed", "where": "advice.py (consensus path)",
     "text": "consensus-слой читал signals_cache.json, который никто не писал: "
             "вето и буст риска x1.5 были недостижимы. Путь удалён 2026-12-16 "
             "(PLAN P2.1); signals_watch.py остался standalone CLI."},
    {"id": "atr_veto_dead", "where": "advice.py:217, :265",
     "text": "ATR-вето волатильности инвертировано и математически недостижимо "
             "(factor клампится в 2.0 при лимите 2.5). Защита от разгона рынка не "
             "работает."},
    {"id": "tiny_samples", "where": "grid_backtest.py:147-160",
     "text": "972 комбинации на символ при выборках 4-45 сделок. Лучшая ячейка DEV "
             "обязана деградировать на холдауте от одного отбора — это ожидание, а "
             "не невезение."},
]


def _quality(sym: str, ana: dict | None, grid_row: dict | None,
             sent: dict, news_line: str, cal: dict) -> dict:
    """Свежесть и покрытие данных инструмента — то, что меняется от прогона к
    прогону. Дефекты метода живут отдельно, в METHOD_CAVEATS."""
    issues = []
    if ana is None:
        issues.append("свечи не получены — направление построить нечем")
    if grid_row is None:
        issues.append("ни одной бэктест-ячейки по инструменту (нет в "
                      "backtest_grid.json) — его картина не валидировалась вообще")
    else:
        ho = grid_row.get("holdout") or {}
        dev = grid_row.get("dev") or {}
        oos = grid_row.get("oos") or {}
        if ho.get("trades") is None:
            issues.append("холдаут пустой: сделок на чужом периоде не набралось")
        elif ho["trades"] < 10:
            issues.append(f"холдаут n={ho['trades']} сделок — на такой выборке край "
                          "не отличим от шума")
        if ho.get("exp") is not None and dev.get("exp") is not None \
                and ho["exp"] < 0 <= dev["exp"]:
            issues.append(f"подбор DEV {dev['exp']:+.2f}R -> холдаут {ho['exp']:+.2f}R: "
                          "конфиг не выдержал чужого периода")
        if oos.get("exp") is not None and ho.get("exp") is not None \
                and oos["exp"] > 0 >= ho["exp"]:
            issues.append(f"OOS 6м {oos['exp']:+.2f}R, холдаут {ho['exp']:+.2f}R — "
                          "край держался только на одном окне")
        if grid_row.get("generated_s"):
            age = (time.time() - grid_row["generated_s"]) / 86400
            issues.append(f"бэктест {age:.0f} д назад ({str(grid_row.get('generated'))[:10]})")
    if not sent:
        issues.append("FXSSI не ответил — контрарианского голоса нет")
    elif sent.get("formed"):
        issues.append(f"снимок розницы от {_when(sent['formed'])}: свежесть снимка "
                      "нигде не сверяется, старый выглядит живым")
    if news_line == "новостей нет":
        issues.append("за 24 ч ни одного релевантного заголовка. Парсер понимает "
                      "только RSS 2.0, Atom отдаёт ноль элементов молча "
                      "(trade_signal.py:187) — пустой слой может быть багом")
    if not cal.get("ok"):
        issues.append("календарь событий не загружен — вето по новостям молчит, и "
                      "ошибка сети неотличима от «событий нет» "
                      "(econ_calendar.py:49-73)")
    elif sym in (cal.get("uncovered") or []):
        issues.append("инструмент не покрыт экономическим календарём "
                      "(нет записи в SYMBOL_CURRENCIES) — новостное вето для него "
                      "не существует")
    if ana and ana.get("params") is None:
        issues.append("в SYMBOL_PARAMS инструмента нет — движок вернёт disabled")
    return {"issues": issues, "n_issues": len(issues), "method": METHOD_CAVEATS}


# ── один символ ─────────────────────────────────────────────────────────────
def build_thesis(sym: str, ctx: dict) -> dict:
    """ctx содержит заранее загруженные дешёвые данные (news, fxssi, grid)."""
    ana = ctx["analysis"].get(sym)
    grid_row = (ctx["grid"] or {}).get(sym)
    sent = (ctx["sentiment"] or {}).get(sym) or {}
    news_line = ctx["news"].get(sym, "новостей нет")
    headlines = ctx["headlines"].get(sym, [])
    veto = ctx["veto"].get(sym) or {"veto": False, "reason": None}
    event = (ctx.get("events") or {}).get(sym)

    if ana is None:
        return {
            "symbol": sym, "ok": False,
            "error": ctx["errors"].get(sym, "анализ не вернулся"),
            "direction": {"direction": "none", "conviction": 0, "agree_tf": 0,
                          "trends": {}, "reasons": [], "risks": []},
            "levels": {}, "timing": _timing(veto),
            "sentiment": sent, "news": news_line, "headlines": headlines,
            "event": event,
            "validation": grid_row,
            "quality": _quality(sym, None, grid_row, sent, news_line, ctx["cal"]),
        }

    d = _direction(ana)
    lv = _levels(ana)
    tm = _timing(veto)
    # тираж и блокирующие условия живут в signals_log (он же измеряет их WR);
    # импорт внутри функции, чтобы не создавать цикл thesis <-> signals_log
    try:
        from liquidity_desk.core.signals_log import classify
        cls = classify(sym, {"levels": lv, "direction": d, "timing": tm,
                             "validation": grid_row, "ok": True})
    except Exception:
        cls = {"tier": None, "tier_text": None, "blocking": [], "dist_atr": None}
    # FXSSI контрарианен по построению: buy>=75% -> sell-байас. Сверяем с нашим.
    sent_note = None
    if sent:
        b = sent.get("bias")
        if d["direction"] == "long" and b == "sell":
            sent_note = ("розница стоит в лонгах — контрарианно этому байасу; "
                         "для лонга это скорее хорошо, чем плохо")
        elif d["direction"] == "short" and b == "buy":
            sent_note = "розница в шортах — контрарианно даёт buy-байас против шорта"
        elif b == "neutral":
            sent_note = "крайности нет, контрарианный фильтр не даёт голоса"

    return {
        "symbol": sym,
        "ok": True,
        "yahoo": YAHOO_SYMBOLS.get(sym),
        "direction": d,
        "levels": lv,
        "timing": tm,
        "tier": cls["tier"],
        "tier_text": cls["tier_text"],
        "blocking": cls["blocking"],
        "dist_atr": cls["dist_atr"],
        "sentiment": sent,
        "sentiment_note": sent_note,
        "news": news_line,
        "headlines": headlines,
        "event": event,
        "validation": grid_row,
        "params": ana.get("params"),
        "quality": _quality(sym, ana, grid_row, sent, news_line, ctx["cal"]),
    }


# ── сборка ──────────────────────────────────────────────────────────────────
def collect(force: bool = False, workers: int = 2) -> dict:
    """Тезис по всем символам. Холодный прогон ~10 с (Yahoo), тёплый — с диска."""
    if not force:
        cached = read_cache()
        if cached:
            cached["cached"] = True
            return cached

    started = time.time()

    # 1. дешёвое — один раз на все символы
    grid = validation_table()

    sentiment = {}
    try:
        import liquidity_desk.data.fxssi as fxssi_mod
        snap = fxssi_mod.fetch_sentiment()
        if snap:
            for s, fpair in fxssi_mod.FXSSI_SYMBOLS.items():
                p = (snap.get("pairs") or {}).get(fpair)
                if not p:
                    continue
                b = fxssi_mod.bias(s)
                sentiment[s] = {"pair": fpair, "buy_pct": p.get("buy"),
                                "sell_pct": p.get("sell"), "spread": p.get("spread"),
                                "bias": b.get("bias", "neutral"),
                                "reason": b.get("reason", ""),
                                "formed": b.get("formed"),
                                "formed_text": _when(b.get("formed"))}
    except Exception as exc:
        sentiment = {"_error": str(exc)}

    news_line, headlines = {}, {}
    try:
        import liquidity_desk.trading.trade_signal as ts
        nd = ts.fetch_news_detail(24)
        news = nd["items"]
        # здоровье фидов наружу: «фид мёртв» обязан быть виден на экране,
        # а не жить только в тестах (шаг 1 раздела 1)
        feeds = nd["feeds"]
    except Exception:
        news, feeds = [], {}
    for s in YAHOO_SYMBOLS:
        # news_bias/news_for_symbol используют .get: новый инструмент без
        # ключевых слов даёт пустой результат, а не KeyError (шаг 2 раздела 1)
        try:
            nb = ts.news_bias(news, s)
            news_line[s] = ("нет новостей" if nb["n_items"] == 0
                            else f"{nb['bias']} · знак {nb['asset_sign']:+d} · {nb['n_items']} заг.")
            headlines[s] = nb["items"][:3]
        except Exception:
            news_line[s] = "новостей нет"
            headlines[s] = []

    cal = {"ok": False, "status": "error", "stale": False,
           "events": 0, "uncovered": []}
    veto = {}
    detail = {"status": "error", "stale": False, "events": []}
    try:
        import liquidity_desk.data.econ_calendar as ec
        detail = ec.fetch_calendar_detail()
        events = detail.get("events") or []
        cal.update({"ok": detail.get("status") == "ok" and not bool(detail.get("stale")),
                    "status": detail.get("status", "error"),
                    "stale": bool(detail.get("stale")),
                    "error": detail.get("error"),
                    "age_sec": detail.get("age_sec")})
        cal["events"] = len(events) if events else 0
        veto, cal["uncovered"] = _calendar_guards(
            YAHOO_SYMBOLS, ec.SYMBOL_CURRENCIES, detail, ec.check_news_veto)
    except Exception:
        events = []
        try:
            import liquidity_desk.data.econ_calendar as ec
            veto, cal["uncovered"] = _calendar_guards(
                YAHOO_SYMBOLS, ec.SYMBOL_CURRENCIES,
                {"status": "error", "stale": False, "events": []}, ec.check_news_veto)
        except Exception:
            veto = {s: {"veto": True, "reason": "economic-calendar unavailable"}
                    for s in YAHOO_SYMBOLS}

    # событие → точка (шаг 3): накопить измерения и отдать ожидание по каждому
    # символу. Сбой модуля не имеет права уронить срез — без ожидания карточка
    # живая, с ним — мёртвая
    exp = {}
    try:
        import liquidity_desk.data.events as ev_mod
        ev_mod.update_history(events)
        for s in YAHOO_SYMBOLS:
            exp[s] = ev_mod.expectation(s, events)
            exp[s]["calendar_status"] = cal.get("status", "error")
            exp[s]["calendar_stale"] = cal.get("stale", False)
    except Exception:
        pass

    # 2. тяжёлое — свечи через Yahoo (платный лимит не трогаем).
    # workers=2 и stagger: 48 параллельных запросов Yahoo обрезает, и прошлый
    # прогон потерял все шесть символов разом.
    analysis, errors = {}, {}
    # банк хранит уже собранный тезис-объект символа, не сырой анализ: свежий
    # срез по нему не строится, а используется прошлый, с честной пометкой возраста.
    # Но банк — только фолбэк для символа, который не удалось собрать сейчас, а
    # не замена свежему сбору: иначе 90 минут показывались бы старые уровни.
    bank = read_good()

    fetcher, source_label, suggested_workers, fidelity = pick_source()

    def one(s):
        y = YAHOO_SYMBOLS[s]
        # отсутствие инструмента в источнике — не ошибка прогона, а факт.
        # Но факт он только для конкретного источника: NO_SOURCE описывает
        # бесплатные API без ключа (Kraken/Binance), а Yahoo даёт и GBP/JPY,
        # и ^GDAXI. Воронка без проверки источника молча режет два инструмента
        # даже когда Yahoo ожил — измерено 24.11.2026 по скриншоту телефона:
        # шапка обещала «все шесть», страница показала четыре.
        if fetcher is not fetch_candles_yahoo and y in NO_SOURCE:
            return s, None, f"нет источника: {NO_SOURCE[y]}"
        # stagger нужен только бесплатному Yahoo: Kraken и платная цепочка уже
        # стоят в очереди у своих троттлеров, и спать дважды — удваивать прогон
        if fetcher is fetch_candles_yahoo:
            time.sleep(0.6 * (list(YAHOO_SYMBOLS).index(s) % 3))
        try:
            return s, analyze_symbol(s, y, fetcher=fetcher), None
        except Exception as exc:
            return s, None, f"{type(exc).__name__}: {str(exc)[:160]}"

    # свежий сбор пробуем по всем символам; force=True тоже обязан обновлять
    # уровни, а не отдавать банк. Платный источник не разрешаем ускорять:
    # лимит жёсткий.
    nw = suggested_workers if suggested_workers < workers else workers
    with ThreadPoolExecutor(max_workers=max(1, nw)) as ex:
        for s, ana, err in ex.map(one, YAHOO_SYMBOLS):
            if ana is not None:
                analysis[s] = ana
            else:
                errors[s] = err

    ctx = {"analysis": analysis, "errors": errors, "grid": grid,
           "sentiment": {k: v for k, v in sentiment.items() if not k.startswith("_")},
           "news": news_line, "headlines": headlines, "veto": veto, "cal": cal,
           "events": exp}

    if not analysis:
        # полный провал: отдаём прошлый хороший срез, а не пустую страницу,
        # и не пишем его в кэш — следующий запуск обязан повториться
        if bank:
            data = {"generated": datetime.now(timezone.utc).isoformat(),
                    "generated_ms": int(time.time() * 1000),
                    "took_ms": int((time.time() - started) * 1000),
                    "source": "банк прошлого успешного среза (" + source_label + ")",
                    "cache_ttl": CACHE_TTL,
                    "symbols": {k: {kk: vv for kk, vv in v.items() if kk != "_ts"}
                                for k, v in bank.items()},
                    "summary": summarize(bank), "breadth": breadth(bank),
                    "degraded": "ни один символ не рассчитан; показан прошлый срез",
                    "errors": errors}
            data["cached"] = False
            return data
        raise RuntimeError("Yahoo не дал ни одного символа: " +
                           "; ".join(f"{k}: {v[:60]}" for k, v in list(errors.items())[:3]))

    symbols = {}
    for sym in YAHOO_SYMBOLS:
        if sym in analysis:
            symbols[sym] = build_thesis(sym, ctx)
        elif sym in bank:
            prev = dict(bank[sym])
            # свежие недешёвые слои подставляем всегда: сентимент, новости и
            # вето дёшевы и должны быть текущими, а не из прошлого прогона
            prev["sentiment"] = (ctx["sentiment"] or {}).get(sym) or prev.get("sentiment") or {}
            prev["news"] = ctx["news"].get(sym, prev.get("news", "новостей нет"))
            prev["headlines"] = ctx["headlines"].get(sym, prev.get("headlines") or [])
            prev["event"] = ctx["events"].get(sym, prev.get("event"))
            prev["timing"] = _timing(ctx["veto"].get(sym) or {})
            prev["stale"] = True
            prev["stale_age_min"] = round(
                (time.time() - float(prev.pop("_ts", 0) or 0)) / 60)
            prev["error"] = prev.get("error") or errors.get(sym)
            symbols[sym] = prev
        else:
            symbols[sym] = build_thesis(sym, ctx)

    # замещение должно быть видно в самом символе, а не только в подписи прогона:
    # человек смотрит карточку, а не шапку
    for sym, t in symbols.items():
        if not t.get("ok"):
            continue
        import liquidity_desk.core.trading_gates as _tg
        t["tradable"] = bool(_tg.is_enabled(sym))
        t["gate_mode"] = _tg.gate_mode(sym)
        f = fidelity(YAHOO_SYMBOLS[sym])
        t["price_fidelity"] = f
        if f == "proxy":
            t.setdefault("quality", {})
            t["quality"]["issues"] = (t["quality"].get("issues") or []) + [
                "цена замещена: " + PROXY_NOTE.get(YAHOO_SYMBOLS[sym], "инструмент взят из другого источника")]
            t["quality"]["n_issues"] = len(t["quality"]["issues"])

    data = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "generated_ms": int(time.time() * 1000),
        "took_ms": int((time.time() - started) * 1000),
        "source": source_label,
        "news_feeds": feeds,
        "yahoo_probe": {"alive": bool(_probe["alive"]), "error": _probe["err"],
                        "probed_s": round(time.time() - _probe["at"]) if _probe["at"] else None},
        "fidelity": {s: fidelity(y) for s, y in YAHOO_SYMBOLS.items()},
        "cache_ttl": CACHE_TTL,
        "symbols": symbols,
        "summary": summarize(symbols),
        "breadth": breadth(symbols),
        "sentiment_meta": {"formed": _when(next((t["sentiment"].get("formed")
                                                 for t in symbols.values()
                                                 if t.get("sentiment")), None)),
                           "error": sentiment.get("_error")},
        "calendar": cal,
    }
    # банк пополняем только успешными символами; неудачный свежий символ
    # сохраняет старую запись с её сроком, а не получает _ts=сейчас
    good = {}
    for sym, rec in bank.items():
        if sym not in analysis:
            good[sym] = dict(rec)
    now_ts = time.time()
    for sym, t in symbols.items():
        if sym in analysis and t.get("ok"):
            good[sym] = dict(t, _ts=now_ts)
    write_cache(data, good)
    data["cached"] = False
    return data


def summarize(symbols: dict) -> list:
    """Порядок «куда смотреть прямо сейчас». Ни одного нового порога: сортировка
    идёт по уже посчитанным полям — движковый сигнал, согласие старших ТФ,
    близость к зоне, число замечаний к данным."""
    rows = []
    for sym, t in symbols.items():
        lv = t.get("levels") or {}
        d = t.get("direction") or {}
        sig = lv.get("engine_signal")
        dist = None
        for k in ("zone_below_pct", "zone_above_pct"):
            if isinstance(lv.get(k), (int, float)):
                dist = abs(lv[k])
                break
        rows.append({
            "symbol": sym,
            "signal": sig if sig in ("buy", "sell") else None,
            "direction": d.get("direction"),
            "conviction": d.get("conviction", 0),
            "zone_dist_pct": None if dist is None else round(dist, 3),
            "kill_zone": (t.get("timing") or {}).get("kill_zone"),
            "veto": (t.get("timing") or {}).get("veto"),
            "n_quality": (t.get("quality") or {}).get("n_issues", 0),
            "ok": t.get("ok", False),
        })
    # живой сигнал движка — всегда выше всего остального
    rows.sort(key=lambda r: (
        0 if r["signal"] else 1,                       # buy/sell от движка
        -(r["conviction"] or 0),                       # согласие ТФ
        0 if r["direction"] in ("long", "short") else 1,
        r["zone_dist_pct"] if r["zone_dist_pct"] is not None else 99,
        r["n_quality"],                                # меньше замечаний — лучше
    ))
    return rows


def breadth(symbols: dict) -> dict:
    """Широта рынка: сколько инструментов смотрят в одну сторону.

    Когда все шесть согласны, «уверенность 3/3» у каждого не различает их между
    собой: это не шесть сетапов, а одно движение. Фронт показывает это как
    отдельную строку, чтобы не выглядеть списком из шести «входить».
    """
    longs = [s for s, t in symbols.items()
             if t.get("ok") and (t.get("direction") or {}).get("direction") == "long"]
    shorts = [s for s, t in symbols.items()
              if t.get("ok") and (t.get("direction") or {}).get("direction") == "short"]
    none_ = [s for s, t in symbols.items()
             if t.get("ok") and (t.get("direction") or {}).get("direction") == "none"]
    total = len(longs) + len(shorts) + len(none_)
    one_sided = total >= 4 and (len(longs) == total or len(shorts) == total)
    if one_sided:
        side = "вниз" if len(shorts) == total else "вверх"
        note = (f"все {total} инструмента смотрят {side} — это одно движение, а не "
                f"{total} отдельных сетапов; размер позиции суммарно не должен "
                "превышать обычный риск на одну сделку")
    else:
        note = None
    return {"long": longs, "short": shorts, "none": none_, "total": total,
            "one_sided": one_sided, "note": note}


if __name__ == "__main__":
    out = collect(force=True)
    for s, t in out["symbols"].items():
        d = t["direction"]
        arrow = {"long": "▲ LONG", "short": "▼ SHORT", "none": "— НЕТ"}[d["direction"]]
        print(f"{s:7s} {arrow:9s} увер.{d['conviction']}/3  "
              f"цена {t['levels'].get('price')}  движок:{t['levels'].get('engine_signal')}  "
              f"гнилых данных:{t['quality']['n_issues']}")
        for r in d["reasons"]:
            print(f"        + {r}")
        for r in d["risks"]:
            print(f"        ! {r}")
        for q in t["quality"]["issues"]:
            print(f"        ? {q}")
    print(f"\n{out['took_ms']} мс, источник: {out['source']}")
