# Legacy-страницы и маршруты

Дата: 31.12.2026. Проверено по `liquidity_desk/webui.py`: HTML-страницы
отдаются только через `_page(...)`; статических mount'ов на `web/` нет.

## Активные страницы (маршрут → файл)

| Маршрут | Файл |
|---|---|
| `/` | `web/desk_v2.html` |
| `/chart` | `web/chart.html` |
| `/paper` | `web/paper.html` |
| `/heat` | `web/heat.html` |
| `/research` | `web/research.html` |
| `/screen` | `web/screen.html` |
| `/faq` | `web/faq.html` |
| `/reviews` | `web/reviews.html` |
| `/strategy` | `web/strategy.html` |
| `/diagnostics` | `web/diagnostics.html` |
| `/validation`, `/replay`, `/verdicts`, `/calibration` | `validation.html`, `replay.html`, `verdicts.html`, `calibration.html` |
| `/plans`, `/closed`, `/export`, `/capital`, `/alerts` | `plans.html`, `closed.html`, `export.html`, `capital.html`, `alerts.html` |
| `/zones-map`, `/reversals`, `/breakouts`, `/pipeline`, `/llm-review`, `/oracle` | одноимённые HTML |

Старые адреса `/v2`, `/desk`, `/classic`, `/tv` — 307-редирект на `/`.

## Удалённые legacy-файлы (31.12.2026)

Следующие файлы не маршрутизировались и не входили в навигацию; они были
удалены вместе с тестами, которые проверяли только их разметку:

| Файл | Почему удалён |
|---|---|
| `web/index.html` | старая таблица-дашборд, нигде не отдавалась |
| `web/desk.html` | старый «оксид»; `/desk` уже редиректит на `/` |
| `web/dashboard.html` | старый дашборд; `/classic` уже редиректит на `/`, вкладки слиты в `/` («Глубже») |
| `web/tradingview.html` | старый TV-макет; `/tv` уже редиректит на `/` |
| `web/legacy/dashboard.html` | архивная копия дашборда, не подключена |
| `tests/render_test.mjs`, `tests/desk_render_test.mjs` | проверяли только удалённые `dashboard.html`/`desk.html` |

Вместо них активные страницы покрыты `tests/soon_pages_render_test.mjs`,
`tests/test_ui_modes.py`, `tests/test_ui_shell.py` и остальными Node
render-тестами; `scripts/project_audit.py` обновлён и больше не читает
удалённые файлы.
