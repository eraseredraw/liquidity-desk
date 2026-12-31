# Трейдерские скиллы: ресёрч и рекомендация

Дата: **31.12.2026**. Запрос: есть ли готовый «супер-скилл» для трейдинга,
который стоит накатить для лучшей работы продукта.

## Что проверено

- Каталог Capy Explore (`explore.search`): по запросам trading/backtesting/
  risk/quant **профильных скиллов нет**; из плагинов есть только брокерские
  интеграции (Robinhood, Webull) — нам не подходят (live/брокер не нужен,
  и они не покрывают наш стек).
- Веб-ресёрч публичных Agent Skills:

| Репозиторий | Что внутри | Плюсы | Риски/минусы |
|---|---|---|---|
| [aperiodic-io/quant-skills](https://github.com/aperiodic-io/quant-skills) | 11 скиллов + исполняемые Python-скрипты: `backtest-audit`, `lookahead-audit`, `overfitting-control`, `performance-metrics`, `signal-evaluation`, `market-data-hygiene`, funding-carry, pairs, execution-tca, portfolio-allocation | Ближе всего к нашей боли: проверка lookahead, fill timing, издержек, overfitting, deflated Sharpe; MIT; есть тесты/демо | Требует numpy/pandas/scipy/statsmodels; ставится через Claude Code marketplace или `npx skills add`; исполняемые скрипты — нужно читать перед запуском |
| [ml4t/skills](https://github.com/ml4t/skills) | 61 **Markdown-only** скилл без скриптов: walk-forward-cv, cpcv, deflated-sharpe, purging-embargo, drift-detection, evaluate-factor и др. | Безопасно (нет исполняемого кода/сети), Apache-2.0, покрывает валидацию и overfitting | Это методички, не готовые расчёты; ставить надо вручную/скриптом |
| [agiprolabs/claude-trading-skills](https://github.com/agiprolabs/claude-trading-skills) | 68 скиллов, crypto/DeFi-first, Solana API, backtesting, risk, walk-forward, tax | Широкий охват, есть risk/position sizing | Много крипто- и API-специфики, лишняя поверхность; для FX/XAU M15 большая часть не нужна |
| [Viprasol-Tech/claude-trading-risk-skills](https://github.com/Viprasol-Tech/claude-trading-risk-skills) | VaR/ES, Kupiec/Christoffersen, stress-testing, drawdown-sizing | Полезно для риск-аудита | Это портфельный риск, а не внутридневные entry-стратегии |

## Вывод

1. **Лучший кандидат — `quant-foundations` из `aperiodic-io/quant-skills`**
   (backtest-audit, lookahead-audit, overfitting-control, performance-metrics,
   signal-evaluation, market-data-hygiene). Код просмотрен, скиллы установлены
   в проектный scope; они тянут numpy/pandas/scipy/statsmodels (statsmodels
   пока не установлен из-за PEP 668).
2. **Самый безопасный вариант — `ml4t/skills`** (только Markdown): можно
   положить в проектные инструкции как чек-лист валидации, без исполняемого
   кода и сети.
3. **Что уже сделано внутри продукта вместо установки:** no-lookahead
   префиксные тесты, next-open/stop-first, явные издержки `measured=false`,
   train/OOS выбор только на train, отдельный paper replay через настоящий
   Risk Engine, фиксация margin cap/издержек, запрет промоушена без
   независимой проверки, а также внутренний
   `research/quant_audit.py` (bootstrap CI среднего net R, t-статистика,
   Monte Carlo drawdown, Benjamini–Hochberg FDR; чистый Python, тесты) и
   anchored walk-forward в `research/m15_strategies.py` (3 фолда, выбор
   параметров только на прошлом). Bootstrap-аудит уже применён к лидерам
   Vembit OOS — все 95% CI включают 0, BH q > 0.7. Это закрывает большую
   часть `quant-foundations`.
4. **Что стоит добавить следующим шагом (без сторонних зависимостей):**
   deflated Sharpe и поправка на multiple testing для всей семьи стратегий
   (сейчас BH применяется к выбранному семейству из 5 p-values), больше
   независимых данных/окон. Это можно сделать чистым Python в `research/` и
   покрыть тестами; bootstrap CI, Monte Carlo drawdown, BH и walk-forward уже
   готовы.

## Решение (обновлено 31.12.2026)

- **Скиллы установлены в проектный scope** `~/.capy/drive/project-home/skills/`:
  - из `aperiodic-io/quant-skills` (MIT, `quant-foundations`):
    `backtest-audit`, `lookahead-audit`, `market-data-hygiene`,
    `overfitting-control`, `performance-metrics`, `signal-evaluation`
    (SKILL.md + скрипты; numpy/pandas/scipy установлены; `statsmodels`
    не установлен из-за PEP 668 — скрипты, которым он нужен, не запускались);
  - из `eraseredraw/awesome-design-skills` (MIT): `clean` и `modern` —
    использованы для визуального прохода `web/redesign.css`.
- Ключевые методики также реализованы внутри как `research/quant_audit.py`
  (bootstrap CI, t-stat, Monte Carlo drawdown, BH) и `walk_forward`.
- Внешние скиллы — только методички/скрипты для ревью; они не подключены к
  live-исполнению и не меняют Risk Engine. Секреты и ключи не коммитим.
