# Legacy-страницы и маршруты

Дата: 31.12.2026. Проверено по `liquidity_desk/webui.py`: HTML-страницы
отдаются только через `_page(...)`; статических mount'ов на `web/` нет.

## Активные страницы (маршрут → файл)

| Маршрут | Файл |
|---|---|
| `/` | `web/desk_v2.html` |
| `/chart` | `web/chart.html` |
| `/paper` | `web/paper.html` |
| `/research` | `web/research.html` |
| `/screen` | `web/screen.html` |
| `/faq` | `web/faq.html` |
| `/reviews` | `web/reviews.html` |
| `/strategy` | `web/strategy.html` |
| `/diagnostics` | `web/diagnostics.html` |
| `/validation`, `/replay`, `/verdicts`, `/calibration` | `validation.html`, `replay.html`, `verdicts.html`, `calibration.html` |
| `/plans`, `/closed`, `/export`, `/capital`, `/alerts` | `plans.html`, `closed.html`, `export.html`, `capital.html`, `alerts.html` |
| `/zones-map`, `/reversals`, `/breakouts`, `/pipeline`, `/llm-review`, `/oracle`, `/heat` | одноимённые HTML |

Старые адреса `/v2`, `/desk`, `/classic`, `/tv` — 307-редирект на `/`.

## Legacy-файлы (не маршрутизируются)

| Файл | Статус |
|---|---|
| `web/index.html` | старая таблица-дашборд, нигде не отдаётся; оставлена как исторический референс |
| `web/desk.html` | старый «оксид»; используется только в `tests/desk_render_test.mjs` и проверках `test_ui_modes.py` |
| `web/dashboard.html` | старый дашборд; используется только в `tests/render_test.mjs` и проверке i18n-ключей |
| `web/tradingview.html` | старый TV-макет; маршрут `/tv` теперь редиректит на `/` |
| `web/legacy/dashboard.html` | архивная копия дашборда; не подключена |

Ни один из этих файлов не отдаётся пользователю и не входит в навигацию
активных страниц. Удалять их сейчас нельзя без переписывания старых
render-тестов (`desk_render_test.mjs`, `render_test.mjs`, проверки
`test_ui_modes.py`/`test_ui_shell.py`); они помечены HTML-комментарием
`LEGACY: not routed` в начале файла.
