# SESSION REPORT · F11 · 2026-12-18 · 763b355

Кодовый коммит F11: `763b355` (`feat(ui): add F11 shared tokens, components and shell`).

## 1. Изменения
- Новые файлы:
  - `web/tokens.css` — единый источник палитры oxide/fable, 10 цветов мест B5 (`--seat-*`), радиусов (`--radius-*`), отступов (`--space-*`), числовой типографики (`--fs-num-*`) и алиасов старых переменных.
  - `web/components.css` — общие блоки (`.panel`, `.card`, `.kv`, `.stat`, `.tag`, `.badge`, `.seat`, `.tblwrap`, `.toast`, `.tabbar`, `.dropdown`, `.spark`, `.zone`, `.marker`), B1 shell bar (`.ld-shellbar`, `.ld-pill`, `.ld-clock`, меню/подменю), B9 статус-бар (`.ld-statusbar`, `.ld-status-item`, `.ld-status-dot`), адаптив `<=768px` и `prefers-reduced-motion`.
  - `web/shell.js` — B1 меню/подменю с aria и клавиатурой, переключатель тем oxide/fable (`ld_theme`), язык через `LD_I18N`, пилюля «N мест · research/demo», UTC-часы + сессия; B9 статус-бар из `/api/health` + `/api/healthz` (свежесть ok/stale порог 90 мин, источник, замещено, без источника, время сервера).
  - `tests/test_ui_shell.py` — 10 тестов F11.
  - `docs/SESSION_REPORT_F11.md`.
- Изменённые файлы:
  - `liquidity_desk/webui.py` — аддитивные read-only маршруты `/tokens.css`, `/components.css`, `/shell.js` (`no-store`); `/api/health` дополнен `substituted_count`/`no_source_count` из `fidelity` кэша тезиса (хелпер `_thesis_cache_fidelity`, существующие поля не изменены).
  - `web/desk_v2.html`, `web/screen.html`, `web/chart.html`, `web/reviews.html`, `web/faq.html` — удалены локальные блоки `:root`, подключены `/tokens.css` + `/components.css`; активные страницы подключают `/i18n.js`, `/mode.js`, `/shell.js`.
  - `web/dashboard.html`, `web/desk.html`, `web/index.html`, `web/tradingview.html`, `web/legacy/dashboard.html` — удалены локальные `:root`, подключены общие CSS-ассеты; legacy-маршрут сохранён.
  - `web/i18n.js` — аддитивно 55 ключей `shell.*` в ru и en.
  - `docs/CHECKLIST.md` — запись F11.
- Коммиты (Conventional Commits):
```text
763b355 feat(ui): add F11 shared tokens, components and shell
```

## 2. Живые прогоны
### pytest -q
```text
366 passed in 15.40s
```
### pytest -q -m "not slow"
```text
362 passed, 4 deselected in 18.40s
```
### pytest --collect-only -q | tail -1
```text
366 tests collected in 3.32s
```
Базовая линия 356 сохранена: 356 + 10 F11 = 366.

### ruff check
```text
ruff check liquidity_desk/webui.py tests/test_ui_shell.py -> All checks passed!
```

### node render-тесты
```text
tests/render_test.mjs: exit 0
tests/desk_render_test.mjs: exit 0
tests/desk_v2_render_test.mjs: exit 0
tests/screen_render_test.mjs: exit 0
tests/chart_render_test.mjs: exit 0
```
Итог: **5/5 OK**.

### Сервер после изменений (`bash scripts/restart_webui.sh`)
```text
деск:  http://127.0.0.1:8000/ (health /api/health -> 200)
```
Проверка HTTP:
```text
/                200 74566b
/screen          200 20220b
/chart           200 29722b
/reviews         200 5797b
/faq             200 26155b
/tokens.css      200 2751b
/components.css  200 11590b
/shell.js        200 18834b
/i18n.js         200 39493b
/api/health      200
/api/healthz     200
/api/overview    200
```
`/api/health` после изменений: `ok=true`, `thesis_cache_age_s=9105.5`, `substituted_count=0`, `no_source_count=0`. В отданном `/` `:root` встречается 0 раз.

## 3. F11 unit-тесты (10 штук)
| # | test | pass/fail | что проверяет |
|---|---|---|---|
| 1 | test_tokens_css_is_single_source | PASS | единственный `:root`, цвета oxide/fable, 10 мест, радиусы, отступы, числовая шкала, mono |
| 2 | test_components_css_has_required_blocks_without_root | PASS | все обязательные классы, `.seat[data-seat]` для 10 мест, `<=768px`, reduced-motion, без `:root` |
| 3 | test_no_page_declares_root_and_all_link_shared_css | PASS | 10 HTML-страниц без `:root`, все подключают `/tokens.css` и `/components.css`; `:root` только 1 раз в `tokens.css` |
| 4 | test_active_pages_include_shell_stack | PASS | 5 активных страниц подключают tokens/components/i18n/mode/shell |
| 5 | test_asset_routes_serve_f11_files | PASS | `/tokens.css`, `/components.css`, `/shell.js` отдают точное содержимое, media type, `no-store` |
| 6 | test_shell_b1_menu_themes_language_clock | PASS | B1: меню/подменю/aria/клавиши/темы/язык/часы/сессии/ссылки разделов |
| 7 | test_shell_b9_status_bar_fields | PASS | B9: health/healthz, порог 90 мин, поля fidelity, «—» при ошибке, тексты из i18n |
| 8 | test_shell_pill_forbids_auto_modes | PASS | пилюля содержит `research/demo`, нет auto/trading/live |
| 9 | test_shell_keys_translated_in_both_languages | PASS | все `shell.*`/`session.*` ключи есть в ru и en; UTC-формат часов |
| 10 | test_health_fidelity_counts_helper | PASS | подсчёт proxy/none в fidelity, устойчивость к пустым/битым данным |

## 4. C2 и сохранность
- `signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`, `journalStats`: не тронуты.
- `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*`-ключи: не тронуты (diff пуст, 17/17 E5c зелёные в полном прогоне 366).
- Фейковых данных, кнопок автоторговли и мартингейла не добавлено; `/api/health` только читает существующий кэш тезиса.
- `mode.js` и существующие ключи `i18n.js` не изменены (только аддитивные ключи).

## 5. F1 статус и следующее действие
- **F1 BLOCKED** без изменений: TwelveData-ключ — заглушка, MT5 M1/тикового экспорта нет, `config/costs.json` `_meta.measured=false`. F11 от F1 не зависит.
- F9 остаётся NO-GO (H70 rejected, 18/20 kill, 0 GO), fallback shape зафиксирован.
- Следующее действие: ждать приёмки F11; следующая фаза UI по контракту — F12+.

## 6. Верификация 2026-12-19 (фоновая сессия)

- Контракт F11 подтверждён на текущем HEAD без изменения кода:
  - единственный `:root` — в `web/tokens.css`; `components.css` и все HTML
    (включая `legacy/`) его не объявляют;
  - B1: 6 групп подменю второго уровня + пункт «Обзор», aria/клавиатура,
    темы `ld_theme` (oxide/fable), RU/EN-переключатель (`ldLangToggle`,
    `ld_lang`, `LD_I18N.setLang`), пилюля «N мест · research/demo»,
    UTC-часы + сессия;
  - B9: `/api/health` + `/api/healthz`, порог stale 90 мин, источник,
    замещено, без источника, время сервера, «—» вместо выдуманных чисел.
- Добавлен тест `test_shell_two_level_menu_and_lang_toggle`
  (13-й в `tests/test_ui_shell.py`): >=6 непустых подменю NAV, ссылка
  «Обзор», RU/EN-кнопки и публичный API языка.
- Прогоны: `pytest -q` **427 passed** (426 + 1 новый тест), `ruff check .`
  clean, node render **7/7 OK**, E5c **17/17**, `grep 'ld_' web/` —
  ключи `ld_journal_v2`, `ld_equity`, `ld_risk`, `ld_lang`, `ld_mode`,
  `ld_theme` не переименованы.
- Код F11 не менялся; коммит верификации — `test(ui): verify F11 shell
  two-level menu and RU/EN toggle`.
