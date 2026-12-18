# Layout

Корень репозитория содержит только метаданные проекта (`README.md`, `LICENSE`,
`pyproject.toml`, `requirements.txt`) и скрытые служебные файлы.

| Каталог | Назначение |
|---|---|
| `liquidity_desk/core/` | общие примитивы: `costs`, `sizing`, `risk_guard`, `trading_gates`, `journal`, `signals_log`, `verdict_log`, `analysis_context`, `decision_debug` |
| `liquidity_desk/data/` | рыночные данные: `providers`, `thesis`, `fxssi`, `finnhub_stocks`, `econ_calendar`, `events`, `crypto_context` |
| `liquidity_desk/trading/` | стратегия/сетапы/алерты/сентинел/индикатор/`advice`/`paper_trading`/`webui` entrypoints |
| `liquidity_desk/research/` | бэктесты, лаборатории, паттерны, lock/flip-симуляторы, `chart` |
| `liquidity_desk/llm/` | `verdict`, `oracle`, `assistant_forecast`, `llm_review`, `verdict_review` |
| `web/` | HTML/JS страницы и `i18n.js` |
| `config/` | file-driven конфиги; `data_source.json` и `alerts_config.json` в `.gitignore` |
| `reports/` | артефакты бэктестов (`backtest_grid.json`, `backtest_stats.json`, `setups_backtest_report.json`) |
| `var/` | runtime state, кэши, логи и журналы; всё кроме `.gitkeep` игнорируется git |
| `scripts/` | рестарт, аудит, Windows-обёртки |
| `tests/` | pytest + Node render smoke tests |
| `docs/` | документация и журнал фаз |

Запуск: `python -m liquidity_desk.webui` из корня репозитория (или
`bash scripts/restart_webui.sh`). CLI-модули также запускаются через `python -m`.
