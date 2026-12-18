"""Шаг 2 ROADMAP раздела 1: типизированный смысл новостей.

Приёмка: инверсия знака по инструменту в типе (asset_sign), границы слов
вместо substring-шума, отсутствие выдуманных знаков у неизвестных
инструментов. Транспорт (парсер/кэш) — в test_news_transport.py.
"""

import sys
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.trade_signal as ts  # noqa: E402


def N(title: str, feed: str = "F") -> dict:
    return {"feed": feed, "title": title, "pub": "", "pub_dt": None}


# ── валютная атрибуция: один заголовок — разные знаки ─────────────────────

def test_hawkish_fed_is_negative_for_gold_and_dollar_pairs():
    """Hawkish Fed → доллар вверх → XAU/USD и EUR/USD вниз (дорожmap: «hawkish
    = USD-negative для золота»)."""
    news = [N("Fed officials hawkish on inflation, higher rates ahead")]
    for sym in ("XAUUSD", "EURUSD", "GBPUSD"):
        d = ts.news_bias(news, sym)
        assert d["asset_sign"] == -1, sym


def test_hawkish_ecb_inverts_direction_for_eur_pairs():
    """Тот же «hawkish», другой центробанк → знак другой: EUR вверх."""
    news = [N("ECB turns hawkish, signals higher rates ahead")]
    assert ts.news_bias(news, "EURUSD")["asset_sign"] == 1   # EUR — база
    assert ts.news_bias(news, "XAUUSD")["asset_sign"] == 0   # USD/EUR — вне модели


def test_boj_hawkish_hits_quote_leg_of_gbpjpy():
    news = [N("BOJ hawkish signals yen strength as board splits")]
    assert ts.news_bias(news, "GBPJPY")["asset_sign"] == -1  # JPY — котировка


def test_risk_off_falls_back_to_table_reaction():
    """Заголовок без центробанка: risk-off → золото +1 (хедж), DAX −1."""
    news = [N("Risk aversion grips markets, recession fears grow after CPI")]
    assert ts.news_bias(news, "XAUUSD")["asset_sign"] == 1
    assert ts.news_bias(news, "DAX")["asset_sign"] == -1


def test_strong_dollar_arrow_is_usd_direction():
    news = [N("Strong dollar returns as yields rise")]
    assert ts.news_bias(news, "XAUUSD")["asset_sign"] == -1
    assert ts.news_bias(news, "GBPUSD")["asset_sign"] == -1


def test_dax_is_inversely_tied_to_own_rate():
    """DAX номинирован в EUR без котировки: hawkish ECB → своя ставка вверх →
    индекс вниз."""
    news = [N("ECB hawkish: rate hike path confirmed by council")]
    assert ts.news_bias(news, "DAX")["asset_sign"] == -1


# ── границы слов: substring-шум уходит ────────────────────────────────────

def test_word_boundaries_kill_substring_noise():
    """«rate» не матчит operate, «cut» не матчит shortcut (дефект #6)."""
    noise = [N("Company operates shortcuts in logistics network")]
    d = ts.news_bias(noise, "EURUSD")
    assert d["n_items"] == 0 and d["bias"] == "neutral" and d["asset_sign"] == 0


def test_multiword_phrases_match_with_boundaries():
    news = [N("Fed signals patience on rate cut path")]
    d = ts.news_bias(news, "DAX")
    assert d["bias"] == "risk_on" and d["asset_sign"] == 1


# ── неизвестный инструмент и пустой срез ──────────────────────────────────

def test_unknown_symbol_gets_zero_sign_not_invented():
    news = [N("Hawkish Fed minutes push yields higher")]
    d = ts.news_bias(news, "NEWSYMBOL")
    assert d["bias"] == "risk_off"  # bias рынок знает
    assert d["asset_sign"] == 0     # реакции инструмента мы не выдумываем


def test_empty_news_is_neutral_zero():
    d = ts.news_bias([], "XAUUSD")
    assert d == {"bias": "neutral", "asset_sign": 0, "n_items": 0,
                 "items": [], "source_health": {}}


def test_mixed_actors_fall_back_to_risk_model():
    """Fed и ECB в одном срезе в разные стороны: валютная атрибуция
    неоднозначна — работает риск-модель."""
    news = [N("Dovish ECB easing cycle calms inflation"),
            N("Hawkish Fed warns on inflation")]
    d = ts.news_bias(news, "DAX")
    assert d["bias"] == "neutral" and d["asset_sign"] == 0  # риск-модель: 1/1


def test_mixed_on_and_off_is_neutral():
    news = [N("Markets rally on stimulus hopes"),
            N("Risk aversion returns as recession fears mount")]
    d = ts.news_bias(news, "DAX")
    assert d["bias"] == "neutral" and d["asset_sign"] == 0


# ── матчинг по инструменту через regex ────────────────────────────────────

def test_asset_keywords_win_over_macro():
    news = [N("Gold slides as strong dollar returns"),
            N("Fed speak scheduled for Tuesday")]
    d = ts.news_bias(news, "XAUUSD")
    assert d["n_items"] == 1 and "Gold slides" in d["items"][0]


def test_macro_fallback_when_no_asset_match():
    news = [N("Fed minutes signal higher rates, yields rise")]
    d = ts.news_bias(news, "DAX")  # DAX-слов в заголовке нет
    assert d["n_items"] == 1 and d["asset_sign"] == -1  # hawkish USD → risk-off → DAX −1


def test_news_for_symbol_regex_not_substring():
    news = [N("Company operators train staff in coordination exercise")]
    assert ts.news_for_symbol(news, "EURUSD") == []


def test_source_health_passthrough():
    feeds = {"ForexLive": {"status": "ok", "n_items": 25}}
    d = ts.news_bias([N("Dovish Fed lifts gold")], "XAUUSD", feeds=feeds)
    assert d["source_health"] == feeds


def test_bias_structure_keys():
    d = ts.news_bias([N("Hawkish Fed")], "EURUSD")
    assert set(d) == {"bias", "asset_sign", "n_items", "items", "source_health"}


def test_unknown_symbol_gets_bias_but_not_currency_sign():
    """У NEWSYMBOL нет ног (база/котировка) и реакции: валютный путь
    недоступен, риск-модель тоже не знает его реакцию — знак 0."""
    news = [N("Hawkish Fed hikes rates again")]
    d = ts.news_bias(news, "NEWSYMBOL")
    assert d["bias"] == "risk_off" and d["asset_sign"] == 0
