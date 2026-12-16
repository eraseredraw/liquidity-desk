#!/usr/bin/env python3
"""replay_pnl.py — PnL-проверка зон реплея на исторических H1-барах.

Запуск:
    python replay_pnl.py --journal replay_journal.json --out report.json \
        --sl 0.75,1.0,1.5 --tp 0.5,1.0,1.5,2.0,3.0 --entry touch

Либо с подтверждением входа:
    python replay_pnl.py --journal replay_journal.json --out report.json \
        --entry confirm --confirm-bars 3

Аргументы:
  --journal    путь к JSON-журналу replay (по умолчанию replay_journal.json)
  --out        путь к выходному JSON отчёту (по умолчанию replay_pnl_report.json)
  --sl         список штратов в ATR (по умолчанию 0.75,1.0,1.5)
  --tp         список целей в ATR (по умолчанию 0.5,1.0,1.5,2.0,3.0)
  --split      доля границы train/test по времени (по умолчанию 0.6)
  --entry      touch (вход на уровне касания) или confirm (ждем закрытия H1
               на нужной стороне + вход следующего бара) (по умолчанию touch)
  --confirm-bars число баров для подтверждения при entry=confirm (по умолчанию 3)
  --refresh    перезагрузить исторические бары Yahoo (по умолчанию использовать
                кэш)

Вывод: таблица n / expectancy / winrate / PF / t-stat для all/train/test при
разных sl/tp. Показывает, profitable ли механика при заданных риск-награде.
"""