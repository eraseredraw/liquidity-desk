# R: что реально имеет доказательства для интрадей-трейдинга FX/XAU/DAX/BTC на OHLCV

Дата: 2027-01-02. Ветка: `research/R`. Код не менялся; документ — только исследование и план проверки.
Все источники открыты и проверены 2027-01-02 (страницы/PDF/исходники). Где удалось скачать только абстракт SSRN — это явно помечено.

## 0. Короткий вывод

1. **Стартовый пакет в основном существует и в основном говорит против розничных SMC/ICT-идей, а не за них.**
   - SSRN 7483658: 44 SMC/ICT-детектора на 496 акциях S&P 500 (2010–2026), 2.20 млн событий, 17.6 млн сделок; против **composition-matched null** ни один из 44 не бьёт случайный вход (BH по 352 гипотезам; лучшие оценки 11–12 bp за 10 дней, p ≥ 0.23). Против нулевого null «значимы» 38 из 44 — это и есть ловушка.
   - SSRN 7830140: 29 рынков, 188 355 вариантов ORB; вне выборки средний вариант **теряет после издержек на каждом рынке**; выбор по in-sample поднимает лишь примерно к нулю. Главный методологический результат — **same-bar ambiguity**: на 5-минутном баре, коснувшемся обоих краёв диапазона, OHLCV не знает, какой стоп сработал первым; в tick-replay 2011–2024 18% дней меняли знак, bar-level давал +0.33R, реалистичный фил — −0.05R.
   - Osler (NY Fed Staff Reports 125 и 150; далее JF 2003 и JIMF 2005): реальные данные книги условных ордеров одного крупного дилера (9 667/9 655 ордеров, 1999–2000). Кластеризация TP/SL у круглых чисел и ускорение тренда после пробоя круглого уровня — **микроструктурный факт**, но данные старые, закрытые, без издержек и без OOS-стратегии. Это объяснение механизма, а не готовая стратегия.
   - fxbacktest.app/research/asian-range-break: фейд азиатского диапазона в FX — монетка (49.4% reversal, z = −1.25, p = 0.213); follow-версия даёт крошечный плюс после спреда (+0.029R, t = 3.9 на 29 737 сделках), но это вендорское исследование, без независимой репликации, и с 2018 года эффект упал до +0.013R. Фейдить нельзя; follow — кандидат только на проверку, не на веру.
   - MQL5 article 22274: **честная отрицательная репликация** meta-labeling на EURUSD H1 (2018–2024): accuracy классификатора 48% (ниже случайной), P&L −625 → −577 → −86 pips, просадка −1392 → −593 → −96 pips. Улучшение P&L/DD — механическое следствие сокращения экспозиции, а не появления edge. Meta-labeling не создаёт альфу; может быть только риск-оверлеем.
   - github joshyattridge/smart-money-concepts: популярная (2 392 звезды, 962 форка, MIT) библиотека **индикаторов**, не стратегия; в коде есть look-ahead/repaint: `swing_highs_lows` использует центрированное окно с `shift(-(swing_length // 2))`, `fvg` — `shift(-1)`, `liquidity` — полный sample `max() - min()`. Без лага и point-in-time пересчёта бэктест на ней недостоверен.
2. **Что имеет реальные доказательства и стоит проверки на наших данных:** time-series momentum / trend following (сильнейшая и самая долгая доказательная база), market intraday momentum (последние 30 минут против остального дня; сильные данные по 60+ фьючерсам, включая DAX, золото и валютные фьючерсы, но с 2013 года в ETF эффект ослаб/после издержек отрицателен), overnight/intraday-декомпозиция (премия за ночь в индексах, но это скорее риск-премия/лонг-тилт, чем нейтральная альфа), и с оговорками — follow азиатского диапазона на JPY-кроссах и прокси на круглые числа/каскады стопов.
3. **Crypto funding/basis carry** имеет сильные доказательства (BIS: средний carry ~10% годовых, до 60% годовых, Sharpe ~0.59 до издержек, но краши/ликвидации), но **на текущем OHLCV-кэше не проверяется**: нет funding/basis истории; движок по `btc_funding_extreme_d1` вернёт `insufficient`. Это кандидат №1 на добавление данных, а не на немедленную имплементацию.
4. **Что выбросить по имеющимся свидетельствам:** SMC/ICT (order blocks, FVG, CHoCH, sweep-fade, liquidity grab), POC-ретест, no-wick, sweep-continuation как класс, Donchian/RSI2/EMA pullback/VWAP как розничные TA-семейства без доказанного edge, generic ORB, fade азиатского диапазона, London fix reversal, meta-labeling как источник альфы, volatility-managed как самостоятельная альфа, short-term reversal как розничная стратегия, martingale/grid/averaging и «топы» Myfxbook/MQL5 как доказательство.
5. **Проверять первым:** time-series momentum на H1 2 года (короткие lookback 24–240 баров, 10 символов, vol-scaling, random baseline, издержки) — как проверку harness и минимальную проверку гипотезы; полноценный вывод по месячному TSMOM — только после данных D ≥ 10 лет. Вторым — market intraday momentum на DAX (после M15/M5 истории), затем XAU; на FX розничные издержки (1.2 bp round-trip) больше ожидаемого дневного эффекта (0.34 bp/день по Baltussen), поэтому FX-фьючерсный эффект на спот-FX скорее всего не выживет.

---

## 1. Как оценивались доказательства (фильтр)

Источник считался доказательством только если есть:
- **числа** (не «прибыльно»), **методология** (правила входа/выхода, стоп/цель, тайминг фила),
- **OOS / walk-forward / holdout** или независимая репликация,
- **издержки** (спред, комиссия, проскальзывание; funding для перпов),
- **контроль** (random-entry / matched null / placebo / multiple-testing correction),
- отсутствие очевидного конфликта интересов (продавец курса/сигналов/EA — только механика, не доказательство).

Маркетинг, «топы» Myfxbook/MQL5, скриншоты, бэктесты без OOS и без издержек — в мусор. Вендорские исследования (fxbacktest.app) помечены как VENDOR: методология прозрачна и данные выложены (CC BY 4.0), но это не peer-review; их нельзя ставить на один уровень с JFE/JF/BIS. SSRN-препринты 2026 года помечены PARTIAL/SSRN: это рабочие статьи, не обязательно peer-review; у части есть конфликт интересов или LLM-ассистирование (раскрыто авторами).

Отдельно: **same-bar stop-first** — наше правило (при касании стопа и цели в одном баре считаем стоп) консервативно и совпадает с выводом SSRN 7830140; но даже оно не устраняет неопределённость, если бар касается обоих краёв, а бэктест «пропускает» такие дни. Пропуск таких дней — источник ложных открытий (t = 7.8 в примере Klinger).

---

## 2. Проверка стартового пакета

### 2.1. SSRN 7483658 — 44 SMC-детектора против composition-matched null

**Существует.** Krishna Harsha Tangirala, «Do Smart Money Concepts Predict Returns? Evidence from 44 Formalised Detectors on S&P 500 Daily Bars, 2010-2026», SSRN, posted 19 Sep 2026, 25 pages, DOI 10.2139/ssrn.7483658.
URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7483658
Статус: VERIFIED (страница SSRN/абстракт; PDF через SSRN не скачался — только abstract/metadata).

**Что показано (числа):**
- 496 акций S&P 500, январь 2010 — июнь 2026; 2.20 млн событий, 17.6 млн смоделированных сделок, 8 горизонтов удержания.
- 44 детектора переведены из двух популярных open-source Pine Script реализаций (LuxAlgo и др.) в формальные правила.
- Каждая сделка сравнивается с **composition-matched null** — безусловной доходностью той же акции (а не с нулём). Календарное время, Newey-West.
- Калибровочное исследование с известным нулевым edge: из трёх тестов только этот держит размер ~номинальный (не более 6.8% при номинальных 5%) при кластеризации сигналов по времени/волатильности.
- Против нулевого null «значимы» 38 из 44; против matched null с Benjamini-Hochberg по всем 352 (44 × 8) гипотезам **ни один концепт не бьёт случайный вход ни на одном горизонте** и ни один не хуже значимо. Rotation test — тоже нет победителей.
- Лучшие точечные оценки: 11–12 bp за 10 дней (оба liquidity-sweep детектора), p ≥ 0.23.
- Для 10 концептов данные исключают edge > 11 bp (низшая смоделированная round-trip стоимость) с 95% уверенностью; медианный минимально детектируемый edge — 47 bp.
- Концепты, отобранные на 3 годах данных, дают **−31 bp OOS** против −35 bp у среднего неотобранного.
- Это **исправленный повторный анализ**: ранее 28 из 42 «били random», 27 из них на самом деле проигрывали; первый драфт этого анализа дал 5 «победителей» из-за формулы дисперсии, которая отвергала 28–41% неинформативных кластеризованных сигналов. Автор документирует, как каждая ошибка создаёт положительный результат из одних и тех же данных.

**Можно ли верить:** да, как сильному отрицательному свидетельству против SMC на дневных акциях США. Ограничения: не peer-review; дневные акции S&P 500, не FX/XAU/DAX/BTC; детекторы формализованы из двух конкретных open-source реализаций; LLM-ассистирование раскрыто. Для наших рынков есть отдельные работы (ниже).

**Вывод для нас:** SMC/ICT как класс — в мусор. Даже если перенести на FX/золото, ожидаемый edge меньше 11–47 bp, а наши round-trip издержки на XAU/DAX 0.8 bp, на FX 1.2–2.0 bp — то есть проверка возможна, но априорная вероятность крайне низка; тратить на неё trials не стоит.

---

### 2.1b. Другие SMC/ICT-работы (важно для FX и золота)

- **SSRN 7430998**, Shepherd Mahadzva, «Smart Money or Costly Folklore? A Systematic Evaluation of ICT/Smart-Money-Concepts Trading Rules in G10 FX», 34 pages, 1 Jul 2026. EURUSD, GBPUSD, AUDUSD, USDJPY на интрадей-ТФ; шесть механически определённых правил ICT/SMC; walk-forward, bootstrap, permutation, holdout. **«No evidence that ICT/SMC concepts work as literally taught»**. При этом три независимо построенных liquidity-sweep механизма (swing equal highs/lows, real order blocks, Asian session ranges) согласованно (65 из 66 fold-selections) показывают, что снятый уровень предсказывает **продолжение**, а не разворот; CHoCH+FVG (подтверждённый FVG-ретестом) наоборот — разворот, который надо фейдить. Флагман EURUSD H1 CHoCH+FVG faded: p = 0.0192, walk-forward efficiency 1.58, holdout +19.3% на 60 сделках, PF 1.50, Monte Carlo ~81-й перцентиль; AUDUSD H1 p = 0.0074, WFE 2.08, 97-й перцентиль — хрупкий. Оба флагмана **проваливают DSR** при любом защитимом числе trials. Был реальный баг в детекторе order blocks, невидимый для статистических гейтов и пойманный только человеком на графике. Не peer-review; независимый автор. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7430998
- **SSRN 7608245**, Khachik Babayans, «Is There Timing in Smart Money? A Pre-Registered Decomposition of Structure-Based Intraday Trading Returns», 16 pages, 13 Oct 2026. Production SMC indicator как rule-based intraday стратегия на spot gold, 1-мин данные 2012–2026, все тесты предзарегистрированы. **Timing-компонент неотличим от нуля** при любом режимном фильтре, цели и бенчмарке; на горизонте 1 час отвергается положительный эффект даже 0.01R на сделку. Возвраты, которые есть, идут от медленного trend-фильтра и правила выхода; net of spread and financing они положительны только в бычьем рынке 2021–2026 и никогда не значимы. Два независимых price feed дают почти полностью разные сигналы, но одинаковую агрегированную доходность. Симметричный random-entry бенчмарк **смещён вверх на 0.06–0.23R** на сделку для trend-gated стратегий и делает нейтральное правило выглядящим вредным. На десяти рынках исход решает стоимость относительно структурного стопа; ни один рынок не прибылен во все периоды; trend filter сам по себе не жизнеспособен после финансирования. Не peer-review. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7608245

**Вывод:** для FX и золота отдельные работы независимо подтверждают отрицательный результат по SMC как taught. Единственные «положительные» флаги (sweep continuation, CHoCH+FVG fade) хрупкие, не проходят DSR и требуют очень аккуратного random baseline; это не основа для имплементации. Важный урок для нашего random-baseline harness: симметричный random-entry может быть смещён для trend-gated стратегий; baseline должен совпадать по стороне, стопу, цели, времени и (если применимо) trend-фильтру, иначе получим ложный положительный результат.

---

### 2.2. SSRN 7830140 — ORB на 29 рынках и same-bar ambiguity

**Существует.** Walter Klinger, «Opening-range Breakouts across 29 Markets: Out-of-Sample Evidence and the Same-Bar Ambiguity Bias in Intraday Backtests», SSRN, posted 29 Dec 2026, 8 pages, DOI 10.2139/ssrn.7830140.
URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7830140
Статус: VERIFIED (abstract; PDF не скачался). Автор раскрывает конфликт: основатель IQTrend (софт для графиков); ORB-правила публичные, его продукты не оцениваются.

**Что показано:**
- 29 рынков: индексы, металлы, энергия, сельхоз; для каждого рынка 370–14 175 вариантов правил (тайминг/ширина бокса, тип входа, стоп, цель, выход по времени, тренд/ширина/gap-фильтры); всего 188 355 вариантов.
- Правила выбираются только на train, один раз оцениваются на holdout; два контроля: те же входы со случайной стороной и трендовый вход без бокса.
- **Вне выборки средний вариант теряет после издержек на каждом рынке**; выбор по in-sample поднимает лишь примерно к нулю. Нет устойчивого cost-resistant edge ни на одном рынке, кроме частичного исключения: **NQ (Nasdaq 100), узкий бокс, stop-order breakout** положителен на 14 годах независимых данных.
- Same-bar ambiguity: если 5-минутный бар касается обоих краёв бокса, OHLC не знает, какой стоп исполнился первым. Пропуск таких дней превратил правило Dow Jones в ложное открытие с t = 7.8; оно исчезло, когда такие бары стали считать убытками. Разрешение по правдоподобному правилу (тренд последнего часа) удвоило NQ edge: +0.07R → +0.15R на сделку.
- В tick-level replay 2011–2024 **18% торговых дней меняли знак**; на этих днях bar-level бэктест в среднем давал +0.33R, а реалистичный фил — −0.05R.

**Можно ли верить:** да, как сильному методологическому и отрицательному результату по generic ORB. Ограничения: 8 страниц, не peer-review; holdout-период и точные издержки в абстракте не раскрыты; NQ-исключение требует отдельной проверки.

**Связанные ORB-работы (все проверены по abstract):**
- **SSRN 7428398**, Mulham Fetna, «Opening-Range Breakout Does Not Survive Trading Costs: A Pre-Registered 225-Cell Study on Sixteen Years of Futures Data», 7 Sep 2026. 9 ликвидных фьючерсов США × 2 якоря сессии × 4 длины OR (5/15/30/60 мин) × 3 выхода + volatility-threshold = 225 ячеек; 16 лет 1-минутных данных (2010–2026); фиксированные exploration/confirmation/reserve окна. **0 из 225** проходят предзарегистрированную планку (t ≥ 2.5 при $25 round-trip, согласие знака по подпериодам, стабильность по годам). Gross на confirmation: +$1.57 млн; при $25 round-trip: −$6.49 млн. Медианный gross edge −0.01 тика; 155 из 225 в пределах 2 тиков от нуля; 5-минутный диапазон — худший; крупнейшая выжившая ячейка проваливает random-anchor control (это volatility expansion, а не информация в открытии сессии). URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7428398
- **SSRN 7785739**, Matthew Yau (University of Toronto), «Does the Opening Range Breakout Work in Nasdaq-100 Futures? Pre-Registered Falsification Tests on Ten Years of One-Minute Data», 4 Dec 2026. NQ, ноябрь 2016 — ноябрь 2026; 5 гипотез, предзарегистрированных до запуска кода; 7 лет development, 3 года sealed holdout. Ни одна гипотеза не поддержана. Baseline 30-мин ORB: development +15.1 тика/сделку (t = 1.75), holdout +33.5 тика (t = 1.35); проходит holdout-правило, но не t ≥ 2. Старт 09:30 не лучше 14 других стартов; фильтры по ширине/тренду/объёму не помогают. Holdout мог надёжно детектировать только edge ~70 тиков/сделку — вдвое больше наблюдённого; 10 лет не отличают скромный edge от нуля. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7785739
- **SSRN 7589980**, Shahmeer Subhani, «The Friday opening-range breakout: a simple, uncorrelated intraday strategy tested against data snooping», 30 Jul 2026, rev. 6 Dec 2026. QQQ 1-мин 2018–2026; 30-мин ORB только по пятницам, стоп = ширина диапазона, выход на закрытии. Net of measured costs: **+0.199R/сделку (t = 3.05)**; Sharpe 1.06 против 0.89 у QQQ; 17 trials → DSR 0.999; только пятница выживает FDR. На NQ futures пятница тоже сильнейшая (t = 2.89), но только после 2018 и незначима на S&P 500 futures. Цена: плечо >4× на большинстве сделок, 95-й перцентиль симулированной просадки **51.3%**. Автор торгует стратегию лично и раскрывает финансовый интерес. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7589980

**Вывод для нас:** generic ORB (включая наши `m15_orb_nr4/nr7`) — в мусор; исключения NQ/QQQ требуют других инструментов и 1-мин данных, и даже они хрупкие/с плечом. Если проверять DAX, то не как «ORB», а как market intraday momentum (ниже), с M15/M5 и явным правилом same-bar.

---

### 2.3. Osler, NY Fed Staff Reports 125 и 150 — кластеры TP/SL у круглых чисел

**Существуют.**
- Staff Report 125 (April 2001), «Currency Orders and Exchange Rate Dynamics: Explaining the Success of Technical Analysis», 45 pages; published: Journal of Finance 58(5), Oct 2003, pp. 1791–1819. URL: https://www.newyorkfed.org/research/staff_reports/sr125.html ; PDF: https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr125.pdf
- Staff Report 150 (July 2002), «Stop-Loss Orders and Price Cascades in Currency Markets», 44 pages; published: Journal of International Money and Finance 24(2), Mar 2005, pp. 219–241. URL: https://www.newyorkfed.org/research/staff_reports/sr150.html ; PDF: https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr150.pdf
Статус: VERIFIED (PDF скачаны, текст извлечён).

**SR125 (что показано):**
- Данные: 9 667 stop-loss и take-profit ордеров одного крупного FX-дилера, 1 сен 1999 — 11 апр 2000; 43% USDJPY, 33% EURUSD, 24% GBPUSD; средний размер ордера $5.8 млн (медиана $3.0 млн).
- Requested execution rates сильно кластеризуются у круглых чисел: в среднем ~8.7% ордеров на уровнях, заканчивающихся на 00; TP — 9.3% на 00, SL — только 4.4% (разница 9.9 п.п.; marginal significance 1.1%).
- Stop-loss buy ордера кластеризуются **чуть выше** круглых уровней (00/50): 7.4% непосредственно ниже 00 против 14.4% в диапазоне 01–10; stop-loss sell — чуть ниже. У TP такой асимметрии нет.
- Кластеризация статистически значима (Anderson-Darling, лучше 0.01%); раунд-числа — не единственный, но самый сильный кластер; уровни 25/75 не особые.
- Механизм: TP отражают тренд (negative feedback), SL усиливают тренд (positive feedback); поэтому у круглых чисел тренд может разворачиваться (TP доминируют), а после пробоя — ускоряться (SL доминируют).

**SR150 (что показано):**
- Данные: 9 655 ордеров, 1 авг 1999 — 11 апр 2000; высокочастотные котировки янв 1996 — апр 1998 (USDJPY, DEM/USD, GBP/USD), NY trading hours.
- Тренды необычно быстрые у уровней, где кластеризуются SL: после пересечения круглого числа за 15 минут USDJPY двигается на 0.0130% больше, чем после пересечения произвольного числа; для DEM/USD — 0.061% против 0.054%; значимость <0.001% (bootstrap по 58 10-дневным интервалам).
- Частота разворота у круглых чисел: 59.3% против 54.8% у произвольных чисел (значимо <0.001%).
- Ответ на SL больше и длится дольше, чем на TP; эффект продолжения значим для часов (минимум 2 часа), разворот — менее 30 минут; на днях уже не значим.
- Вывод: SL-ордера способствуют «price cascades» и жирным хвостам; рынок реагирует на неинформативный order flow.

**Можно ли верить:** данные уникальны и peer-reviewed, но:
- 1996–2000, до десятичной реформы и до современного электронного рынка; один банк; закрытая книга ордеров; нет издержек и нет OOS-стратегии; результаты на днях не значимы.
- Современные свидетельства: Lallouache & Abergel (2014), EBS order book EURUSD/USDJPY после 10-кратного уменьшения тика: значительная доля лимитных ордеров всё ещё ставится на старых круглых уровнях/половинах; автоматические трейдеры ставят на тик впереди; кластеризация сохраняется, но её носители — в основном ручные трейдеры (https://arxiv.org/html/1307.5440v3).
- Bitcoin: Urquhart (2017), «Price clustering in Bitcoin», Economics Letters 159:145–148: >10% цен заканчиваются на 00, но **значимой закономерности доходности после круглого числа нет** (https://eprints.soton.ac.uk/412873/). Это прямой аргумент против торговли round-number на BTC по OHLCV.

**Вывод для нас:** механизм реален, но на OHLCV мы видим только прокси (пересечение/касание уровня), без книги ордеров; ожидаемый эффект после издержек не доказан, на BTC — отрицательный результат. Низкий приоритет; в топ-5 только как «прокси-тест с низкой ожидаемой силой».

---

### 2.4. fxbacktest.app/research/asian-range-break — фейд/продолжение азиатского диапазона

**Существует.** «Does the Asian Range Break Fade or Follow? 23,520 Days Measured», FxBacktest, Sep 2026, автор Vasil K. (CEO), reviewed by team. URL: https://fxbacktest.app/research/asian-range-break/ ; бэктест с издержками: https://fxbacktest.app/asian-range-breakout/ ; индекс: https://fxbacktest.app/research/ .
Статус: VENDOR (не peer-review; методология прозрачна, данные CC BY 4.0; вендор продаёт бэктестинг).

**Что показано (симметричная гонка, без свободных параметров):**
- Данные: Dukascopy bid-side M15, 22 инструмента (13 FX, золото, серебро, Brent, 4 индекса, 2 крипты), 2021-12-27 — 2026-08-14; из-за лимита 100k баров FX начинается с августа 2022, крипта — с октября 2023.
- Азиатский диапазон: high/low 00:00–06:59 UTC. Первый пробой в 07:00–20:45 UTC. Гонка: продолжение = +1 высота диапазона от пробоя; разворот = противоположная сторона (тоже 1 высота). Симметрия даёт fair 50%.
- 23 520 дней, 17 593 разрешённых гонок. В FX (13 пар, 9 598 разрешённых): reversal **49.4%**, z = −1.25, p = 0.213 — монетка.
- ETH/USD: continuation **58.2%** (z = −4.23, p < 0.001); BTC/USD 55.0% (z = −2.67); только ETH проходит Bonferroni. Индексы «пилятся»: US30 ломает обе стороны в 68.1% дней, US100/US500 — 62.8%. Pooled 48.95% (p = 0.005) — значимость целиком из крипты; без двух крипт исчезает.
- Бэктест с издержками (8 рынков, 54 548 сделок, 2010–окт 2026, Dukascopy 15M, спред включён, same-bar = loss, random-entry control):
  - Follow 16:00 London: 29 737 сделок, win 41.9%, **+0.029R** после спреда (t = 3.9), до спреда +0.067R, edge vs random +0.042R (t = 5.1).
  - Follow 2R: +0.017R (t = 2.6); Follow 1R: −0.002R (t = −0.4).
  - Fade 16:00: −0.082R (t = −4.2); Fade 2R: −0.145R (t = −17.4); Fade 1R: −0.193R (t = −31.3). До спреда fade 1R +0.007R — монетка; спред съедает 0.201R на fade против 0.037R на breakout.
  - По парам: USDJPY follow +0.103R (2010–17 +0.120 / 2018–26 +0.089); EURJPY +0.082R (+0.137 / +0.035); GBPUSD +0.048R; GBPJPY +0.031R; EURGBP +0.018R; EURUSD +0.008R (+0.047 / −0.025); AUDUSD −0.022R; Gold −0.028R. Follow since 2018: +0.013R.
- Авторы честно пишут, что 8 рынков × 3 выхода = 24 шанса, EURUSD fade +0.212R (t = 2.8) не проходит эту планку; золото — худший для fade (−0.445R).

**Можно ли верить:** как вендорскому исследованию — да, методология сильная (симметричная гонка, random control, спред, same-bar loss, разбиение по половинам), но:
- нет peer-review и независимой репликации; 8 рынков × 3 выхода — multiple testing;
- follow-эффект крошечный (+0.029R после спреда) и с 2018 упал до +0.013R; в нашей модели издержек к спреду добавляется комиссия (FX 0.5 bp round-trip), что для EURUSD/большинства пар может обнулить +0.029R; для USDJPY/EURJPY остаётся тонкий плюс;
- фейд — однозначно в мусор (до спреда монетка, после спреда −0.08…−0.19R);
- на наших 10 символах нет EURGBP, но есть USDJPY/EURJPY/GBPJPY/GBPUSD/EURUSD/AUDUSD/XAUUSD; follow можно проверить на M15 (нужна история M15 от D; текущие 15m 5d недостаточны).

**Вывод для нас:** не «рабочая стратегия», а один из немногих конкретных cost-inclusive кандидатов на наших символах; проверить follow на USDJPY/EURJPY с комиссией и random baseline, с ожиданием, что edge после комиссии ~0.03–0.07R и может исчезнуть.

---

### 2.5. MQL5 article 22274 — meta-labeling/triple barrier, честная репликация

**Существует.** Patrick Murimi Njoroge, «Meta-Labeling the Classics (Part 1): Filtering and Sizing RSI Trades», MQL5 Articles, 29 May 2026. URL: https://www.mql5.com/en/articles/22274
Статус: VERIFIED (полный HTML скачан и разобран).

**Что показано (числа):**
- Данные: MetaTrader 5 export EURUSD H1, январь 2018 — декабрь 2024, 43 103 бара, без zero-range артефактов; спред из MT5 export (медиана 0.90 pips) вычитается из каждой сделки.
- Split: train 2018–2021 (790 сигналов после NaN warmup), test 2022–2024 (576 сигналов, 100% OOS). RSI period 14 не настраивался; 27 признаков на сигнальном баре; Random Forest; triple-barrier: TP/SL = 1.5 × ATR(14), max holding 24 бара; label +1 если TP раньше, −1 если SL или истечение с отрицательным возвратом.
- Test accuracy классификатора **48%** — ниже случайной; win rate approved trades 43.0% ниже, чем plain RSI 49.3%; фильтр не отобрал лучшие сигналы.
- Три трека на 576 OOS-сигналах:
  - Plain RSI: 576 сделок, WR 49.3%, avg win +29.8 pips, avg loss −31.1 pips, PF 0.93, P&L **−625 pips**, max DD **−1 392 pips**.
  - Meta-labeled: 121 сделка, WR 43.0%, PF 0.72, P&L **−577 pips**, max DD **−593 pips**.
  - Meta + bet-sized (размер = clip((p−0.5)/0.5, 0, 1)): 121 сделка, WR 43.0%, PF 0.72, P&L **−86 pips**, max DD **−96 pips**.
- Автор прямо пишет: стратегия не становится прибыльной; accuracy 48% ниже chance; снижение DD на 93% — механическое следствие сокращения числа сделок и размера позиции (экспозиции), а не предсказательной силы; «central claim is not that a meta-classifier can reliably identify winning RSI signals».

**Можно ли верить:** это честная отрицательная репликация, и она ценна именно этим. Ограничения: не peer-review; один символ, один 3-летний тест; только спред (без комиссии/проскальзывания); нет random baseline; primary RSI сам убыточен; 576 сигналов — мало для ML; 27 признаков и RF без вложенной CV (но split по времени честный). Вывод: meta-labeling/triple barrier **не создаёт edge**; может уменьшить DD/экспозицию, но это риск-менеджмент, а не альфа. Если primary-стратегия имеет положительный edge, meta-labeling может улучшить sizing — но проверять это нужно после того, как найден primary edge.

---

### 2.6. github joshyattridge/smart-money-concepts

**Существует.** https://github.com/joshyattridge/smart-money-concepts ; MIT; v0.0.27; 2 392 stars, 962 forks, 29 open issues; last push 2026-04-03; README прямо говорит: «for educational purposes only… Do not use this indicator as a sole decision maker». Статус: VERIFIED (README и `smartmoneyconcepts/smc.py` скачаны и прочитаны).

**Что это:** библиотека индикаторов ICT/SMC (FVG, swing highs/lows, BOS/CHoCH, order blocks, liquidity, previous high/low, sessions, retracements). Это **не стратегия и не бэктест**: нет правил входа/выхода, нет издержек, нет OOS, нет метрик.

**Look-ahead/repaint в коде (важно для любого, кто берёт её в бэктест):**
- `swing_highs_lows`: `ohlc["high"].shift(-(swing_length // 2)).rolling(swing_length).max()` — центрированное окно, использует **будущие** бары для подтверждения свинга; свинг становится известен только через `swing_length // 2` баров, а колонка перерисовывается. В README это описано как «highest high out of the swing_length amount of candles before and after».
- `fvg`: `ohlc["high"].shift(1) < ohlc["low"].shift(-1)` — FVG подтверждается следующим баром (`shift(-1)`); без лага это look-ahead на один бар.
- `bos_choch`: ищет пробой в `ohlc[...][i + 2:]` и удаляет незакрытые структуры; сигнал/`BrokenIndex` знает будущее.
- `liquidity`: `pip_range = (ohlc["high"].max() - ohlc["low"].min()) * range_percent` — **полный sample** max/min, то есть нормализация знает будущее; `Swept` ищет будущий бар; группы формируются с использованием будущих свингов.
- Нет тестов на look-ahead; в репозитории есть коммит «Add note about failing tests».

**Можно ли верить:** как справочник механик — да; как доказательство edge — нет. Для честного бэктеста нужен сдвиг сигналов на подтверждение (минимум `swing_length // 2` для свингов, +1 для FVG), point-in-time диапазон для liquidity и никакого использования `Swept`/`BrokenIndex` в момент сигнала. Даже после исправления остаётся вопрос: почему это должно работать после издержек? Ответа нет; SSRN 7483658/7430998/7608245 дают отрицательные результаты.

---

## 3. Другие кандидаты с доказательствами

### 3.1. Time-series momentum / trend following (сильнейшая доказательная база)

**Механизм:** доходность инструмента за прошлый период (1–12 месяцев) положительно предсказывает его будущую доходность; позиция long/short по знаку прошлого excess return, размер обратно пропорционален волатильности. Причины: under-reaction/over-reaction, risk management, хеджирование, центральные банки, CTA-потоки.

**Доказательства:**
- **Moskowitz, Ooi, Pedersen (2012), «Time series momentum», JFE 104(2):228–250.** 58 ликвидных фьючерсов/форвардов (индексы, валюты, товары, облигации), 1985–2009 (более 25 лет). Прошлый 12-месячный excess return положительно предсказывает будущий; 12-месячный TSMOM положителен **для всех 58** контрактов, 52 из 58 значимы на 5%. Диверсифицированный портфель: Sharpe > 1 годовых (≈2.5× Sharpe рынка акций), alpha ≈1.58% в месяц (4.75% в квартал) относительно стандартных факторов; положителен в 90% случаев по lookback/holding; лучший в экстремальных рынках. URL: https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf
- **Hurst, Ooi, Pedersen (2017), «A Century of Evidence on Trend-Following Investing», JPM 44(1):15–29.** 67 рынков, 1880–2016; комбинация 1/3/12-месячных TSMOM, vol-target 10%, ежемесячный ребаланс. Положительная доходность **в каждом десятилетии**; средний Sharpe по 67 рынкам ~0.4; положителен в 8 из 10 крупнейших кризисных просадок 60/40; результаты до и после симулированных transaction costs и 2-and-20 fees; первое десятилетие — OOS к Moskowitz et al. (данные с 1985). URL: https://www.aqr.com/-/media/AQR/Documents/Insights/Journal-Article/AQR-JPM-Fall-2017.pdf
- **Осторожно: последнее десятилетие слабее.** AQR «You Can't Always Trend When You Want» (2020, JPM, DOI 10.3905/jpm.2020.1.133): недавняя слабость trend-following объясняется главным образом **меньшим средним размером движений рынков**, а не ухудшением способности ловить движения или диверсификацией. URL: https://www.aqr.com/-/media/AQR/Documents/Journal-Articles/JPM-You-Cant-Always-Trend-When-You-Want.pdf . Также «Breaking Bad Trends» (2023, FAJ, DOI 10.1080/0015198x.2023.2270084) документирует негативное влияние разворотов тренда на месячные trend-стратегии.
- **FX-специфика:** Menkhoff, Sarno, Schmeling, Schrimpf (2012), «Currency momentum strategies», JFE (BIS WP 366). 48 валют, 1976–2010; cross-sectional momentum даёт до **10% годовых** (MOM(1,1) ≈9.46% до издержек), не объясняется carry/традиционными факторами; после полных котировочных bid-ask спредов лучшая стратегия падает с ~9.46% до ~4% годовых, многие стратегии обнуляются; при реалистичных 75%/50% спреда MOM(1,1) >7% годовых в подвыборке с более низкими спредами/позднем периоде; turnover >70% в месяц. URL: https://bis.org/publications/working-paper-366-currency-momentum-strategies.pdf
- **Crypto:** Liu, Tsyvinski, Wu (2022), «Common Risk Factors in Cryptocurrency», JF (NBER w25882). 1 707 монет; три фактора market/size/momentum; 1/2/3/4-недельный momentum даёт ~2.7/3.3/4.1/2.5% недельного excess return long-short; momentum сильнее среди крупных монет (4.2% против 0.6% в small). URL: https://nber.org/system/files/working_papers/w25882/w25882.pdf . Но это cross-section, не TSMOM одного BTC; на BTCUSD 2 года H1 можно проверить только короткий TSMOM.
- **Quantpedia** (вторичный скрининг, не первичное доказательство) перечисляет TSMOM с OOS QuantConnect-реализацией: https://quantpedia.com/strategies/time-series-momentum-effect

**Почему может работать:** поведенческие/риск-механизмы, не арбитраж; сохраняется в разных классах активов и веках. **Риск переобучения:** средний (параметры 1/3/12 мес., vol target; не подгонять под наши 2 года); главный риск — не overfit, а **нехватка данных**: на 2 годах H1 нельзя проверить 12-месячный TSMOM; на 6 месяцах D1 — тем более. Нужны 10+ лет от D.

**Ожидаемый эффект:** диверсифицированный портфель из 10 символов: Sharpe ~0.3–0.8 (по Hurst средний рынок ~0.4; Moskowitz >1 на 58 фьючерсах); на одном инструменте шумно; издержки для месячного TSMOM малы (1–2 bp на сделку против месячной волатильности ~2–5%), для H1 короткого TSMOM издержки существенны (см. таблицу 5.1).

---

### 3.2. Market intraday momentum (последние 30 минут)

**Механизм:** доходность «остального дня» (от предыдущего закрытия до 30 минут до закрытия) положительно предсказывает доходность последних 30 минут; причина — hedging demand короткой гаммы (маркет-мейкеры опционов, leveraged ETFs), late-informed trading, rebalancing. Возврат/реверс на следующих днях.

**Доказательства:**
- **Gao, Han, Li, Zhou (2018), «Market intraday momentum», JFE 129(2):394–414.** SPY 1993–2013 (1-мин). Первая получасовая доходность (от прошлого закрытия) предсказывает последнюю получасовую; R² = 1.6%, OOS R² = 1.4%; стратегия (long/short last 30 min по знаку first 30 min) даёт **6.67% годовых, vol 6.19%, Sharpe 1.08** против buy-and-hold 6.04%/20.57%/0.29; сильнее в волатильные дни, дни высокого объёма, рецессии, макро-новости; есть в 10 других ETF. Комиссии игнорируются; bid-ask после июля 2001 снижает доходность до ~4.46% годовых (вторичный разбор paperswithbacktest; в абстракте не указано). URL: https://www.sciencedirect.com/science/article/abs/pii/S0304405X18301351
- **Baltussen, Da, Lammers, Martens (2021), «Hedging demand and market intraday momentum», JFE 142(1):377–403.** **Более 60 фьючерсов** (equity index, bonds, commodities, currencies), дек 1974 — май 2020. Доходность последних 30 минут положительно предсказывается доходностью остального дня (r_ROD) **везде**; R²OOS: equity 2.88% (t = 7.29), bonds 0.60% (t = 5.97), commodities 0.07% (t = 3.63), currencies 0.26% (t = 4.57). Стратегия η(r_ROD) (long/short last 30 min по знаку r_ROD): equity **6.86% годовых, vol 3.96%, Sharpe 1.73**; bonds 2.16%/1.33%/1.62; commodities 4.34%/3.05%/1.42; currencies 0.85%/0.98%/0.87; success 0.53–0.55; эффект реверсирует в следующие дни. **Издержки в основную таблицу не включены**; в сноске: при стоимости 1 тик на S&P 500 futures net Sharpe положителен; «might not be exploitable to many investors after accounting for transaction costs». В выборке есть DAX futures, золото (COMEX GC), 8 валютных фьючерсов. URL: https://academicweb.nd.edu/~zda/intramom.pdf
- **Li, Sakkas, Urquhart (2022), «Intraday time series momentum: global evidence and links to market characteristics», Journal of Financial Markets 57:100619.** 16 развитых рынков; ITSM экономически и статистически значим; глобальная общность ограничена, региональная сильнее; US first half-hour даёт cross-country предсказуемость; глобальный EW-портфель даёт значимые альфы; OOS R² положителен в 10 рынках. URL: https://centaur.reading.ac.uk/95566/1/Accepted-Version.pdf
- **Критика/decay после публикации (важно!):**
  - Temperance Capital (19 Nov 2026): репликация на SPY 2000–2019 (1-мин): общий slope 0.060, t = 3.30, R² 1.39%; но в 2013–2019 slope 0.003, **t = 0.20**; последние 30 минут в среднем двигаются лишь на 20.1 bp; без издержек, in-sample. URL: https://temperancecapital.substack.com/p/market-intraday-momentum-replicates
  - Dead Signals Lab (2026): репликация GHLZ на SPY/QQQ/IWM/DIA, 1-мин, 2014–2026 (с 2 bp round-trip cost): **net отрицателен во всех четырёх**; среднее −2.30 bp/день (t = −5.17), ~−5.8% годовых; winning days 43–49%; в SPY/DIA знак даже отрицательный (intraday reversal). URL: https://deadsignalslab.substack.com/p/replication-intraday-momentum-eight
  - MDPI Risks 2024 «Market Predictability Before the Closing Bell Rings» (2007–2018): overnight и intraday momentum со временем ослабли. URL: https://www.mdpi.com/2227-9091/12/11/180
  - APAC evidence (Pacific-Basin Finance Journal 2023): репликация Gao et al. на APAC, OOS R² 1.7% (r1), 0.5% (r_{n-1}), 2.3% (оба). URL: https://doi.org/10.1016/j.pacfin.2023.102086
- **Crypto:** Shen, Urquhart, Wang (2022), «Bitcoin intraday time-series momentum», Financial Review 57(2):319–344: BTC 24/7, используют объём как прокси торгового времени; first half-hour положительно предсказывает last half-hour; in-sample и OOS; экономические выгоды; драйвер — liquidity provision. URL: https://centaur.reading.ac.uk/100181 . Wen, Bouri, Xu, Zhao (2022), SSRN 4080253: BTC 2013–2020, intraday momentum и reversal; зависят от jumps/FOMC/liquidity/COVID; timing-стратегия бьёт buy-hold. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4080253 . Издержки в абстрактах не заявлены; наш BTC spot round-trip 20.3 bp — огромный барьер.

**Почему может работать:** структурный hedging demand короткой гаммы; на фьючерсах и в индексах эффект сильнее, чем в отдельных акциях. **Риск переобучения:** высокий, если подбирать окно/стоп/фильтры; надо фиксировать r_ROD→last 30 min и не плодить варианты. Главный риск — **decay после 2013** и издержки; эффект на ETF после публикации исчез/стал отрицательным, на фьючерсах данные до 2020 сильные, но после 2020 требуют свежей проверки.

**Ожидаемый эффект на наших данных (расчёт по Baltussen Table 6 / 252 против нашего cost):**
| Класс | Gross в день | Наш round-trip cost | Net в день | Net/Gross |
|---|---:|---:|---:|---:|
| Equity index futures (DAX) | 2.72 bp | 0.80 bp (DAX assumption) | 1.92 bp | 71% |
| Commodity futures (XAU) | 1.72 bp | 0.80 bp (XAU assumption) | 0.92 bp | 54% |
| Currency futures (FX) | 0.34 bp | 1.20 bp (EURUSD assumption) | −0.86 bp | отрицательный |
| Bond futures | 0.86 bp | 0.80 bp | 0.06 bp | 7% |

То есть **DAX — первый кандидат**, XAU — второй, FX на розничных спредах — скорее нет. Это грубая оценка (у нас H1, а не M5; нет проскальзывания; DAX/XAU издержки — assumption), но порядок величин полезен.

---

### 3.3. Overnight / intraday decomposition и сессионная сезонность

**Механизм:** доходность делится на overnight (close→open) и intraday (open→close); разные клиентелы торгуют в разные периоды; overnight-премия/моментум и intraday-реверс; в индексах overnight доходность положительна, intraday — отрицательна (риск-премия за ночь/неликвидность).

**Доказательства:**
- **Lou, Polk, Skouras (2019), «A tug of war: Overnight versus intraday expected returns», JFE.** 14 стратегий: прибыль либо целиком overnight (reversal, momentum), либо целиком intraday, часто с противоположными знаками; overnight winner-loser hedge даёт **3.47% в месяц** (t ≈ 16.6–16.8); эффект держится годами. URL: https://doi.org/10.1016/j.jfineco.2019.03.011 ; PDF: https://researchonline.lse.ac.uk/id/eprint/87481/7/Polk_Tug%20of%20War.pdf
- **Liu & Tse (2017), «Overnight returns of stock indexes: Evidence from ETFs and futures», IREF 48:440–451.** 1999–2014: overnight returns US ETF и большинства международных index futures значимо положительны, intraday — отрицательны; overnight vol ниже; risk contribution trading hours выше; для US ETF/futures overnight return предсказывает first half-hour (отрицательно) и last half-hour (положительно) OOS. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2921758
- **«The Rhythm of the Night: Some Anomalies in Open and Close Prices of Polish and German Blue-Chip Stocks» (Springer 2020)** — на польских и немецких blue-chip (включая DAX) доходность в закрытые часы выше, чем в открытые; обсуждают news flow, liquidity, bid-ask. URL: https://link.springer.com/chapter/10.1007/978-3-030-43078-8_1
- **fxbacktest London fix month-end** (VENDOR, Sep 2026): 16:00 London fix — реальный intraday event на 11 инструментах; на обычных днях реверса после фикса нет (0.01 bp, t = 0.04); на последнем бизнес-дне месяца движение 10.1 bp против обычных 5.5 bp (2.31×; permutation p = 0.0007), затем откат 2.71 bp в следующий час (n = 17, 12/17, t = 2.14). Но: **направленного edge нет** (sign hit-rate 8/16), 2.71 bp = 0.27 pips EURUSD — меньше спреда; авторы сами пишут «too small to trade on its own; do not trade the reversal». URL: https://fxbacktest.app/research/london-fix-month-end/
- **fxbacktest index overnight gaps** (VENDOR): 9 722 overnight breaks + 2 761 weekend breaks на 4 index CFDs (US500/US100/US30/GER40); медианный overnight gap 7.4–8.0% дневного диапазона, 89.2–90.7% закрываются в течение 24ч, ~половина в первый час; weekend gap 16.2–17.6% дневного диапазона, только 22.0–35.8% в первый час; reopen print занижает gap на ~32%; хвост: 5.5% > половины дневного диапазона, 1.3% > полного. Это описательная статистика, не P&L после издержек. URL: https://fxbacktest.app/research/index-overnight-gaps/

**Почему может работать:** структурная премия за риск/неликвидность ночи и поток клиентел; но это **не market-neutral альфа**, а лонг-тилт/риск-премия с crash risk. **Риск переобучения:** средний; главное — decay (1999–2014) и то, что overnight premium может быть съеден финансированием/свопом (у нас swap 0.2 bp/день ≈ 6 bp/мес) и гэп-риском. **Как проверить:** DAX H1/D1: close→open vs open→close; long overnight / flat intraday; random baseline по времени; net of swap/financing; проверить 2015–2026 vs 1999–2014; D1 6mo недостаточно, нужны 10+ лет от D.

---

### 3.4. Volatility-managed / vol targeting (оверлей, не альфа)

**Механизм:** масштабировать экспозицию обратно пропорционально недавней реализованной дисперсии; vol предсказуема, а expected return — нет, поэтому Sharpe растёт.

**Доказательства:**
- **Moreira & Muir (2017), «Volatility-Managed Portfolios», JF 72(4):1611–1644.** Масштаб по inverse previous-month realized variance; для market alpha **4.9% годовых**, appraisal ratio 0.33, **+25% к Sharpe buy-and-hold**; альфы для value/momentum/profitability/ROE/investment/BAB и currency carry; Sharpe increases 50–100% исходного Sharpe (по тексту). URL: https://www.nber.org/papers/w22208 ; PDF: https://nber.org/system/files/working_papers/w22208/revisions/w22208.rev0.pdf
- **Критика:** Cederburg, O'Doherty, Wang, Yan (2020), «On the performance of volatility-managed portfolios», JFE 138(1):95–117. 103 equity стратегии: volatility-managed версии выигрывают по Sharpe в 53 случаях, оригинальные — в 50; только 8 значимых различий; spanning alphas положительны (77/103), но **не реализуемы в реальном времени**; out-of-sample версии обычно дают **меньший CER и Sharpe**, чем простые unmanaged портфели (пример: combination volatility-managed market + unmanaged market Sharpe 0.42 против 0.46 unmanaged; CER ниже). URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3357038 ; PDF: https://www.lehigh.edu/~xuy219/research/COWY.pdf

**Вывод:** vol targeting — стандартный риск-оверлей (особенно для momentum/trend, где Cederburg et al. признают положительные результаты для MOM/ROE/BAB), но **не самостоятельный источник альфы**. Не включать в топ-5 как отдельную стратегию; применять как sizing-правило к TSMOM/intraday momentum и проверять net Sharpe/DD против фиксированного размера.

---

### 3.5. Crypto funding/basis carry (сильные доказательства, но нет данных в кэше)

**Механизм:** perp funding и futures basis — плата за leveraged long; cash-and-carry (long spot, short futures/perp) собирает carry; funding extremes отражают перекос позиционирования и могут предсказывать разворот/краши.

**Доказательства:**
- **Schmeling, Schrimpf, Todorov (2023), BIS Working Paper 1087 «Crypto carry»** (published Management Science 2026, DOI 10.1287/mnsc.2024.05069). Carry (futures−spot) может достигать **60% годовых**, в среднем **~10% годовых** (апр 2019 — янв 2022) для BTC/ETH; простой cash-and-carry даёт ~10% годовых, hedged от цены; Sharpe стратегии **~0.59 годовых до transaction costs** для 1-месячного BTC; severe drawdowns и риск ликвидаций; carry предсказывает ликвидации short futures (рост carry на 10% → больше ликвидаций); высокий carry предсказывает будущие краши цен и рост стоимости crash insurance; драйверы — convenience yield, trend-chasing/attention мелких инвесторов, нехватка arbitrage capital. URL: https://www.bis.org/publ/work1087.pdf
- **Memon, Anklesaria-Dalal, Mishra (2026), «Extreme Perpetual Futures Funding and Subsequent Bitcoin Returns: Intraday Evidence from Binance»**, Advanced International Journal of Multidisciplinary Research, DOI 10.62127/aijmr.2026.v04i04.1493. Binance BTCUSDT perp funding 10 сен 2019 — 10 авг 2026; 15-мин spot; extreme funding ex ante по mid-rank percentile в предыдущих 180 днях (нижний/верхний дециль); extreme negative funding → средний 24-часовой возврат BTC **+0.506%** (t, Wilcoxon, directional; устойчиво к FDR); extreme positive — нет сопоставимого 24ч эффекта; HAC-регрессия: +0.491 п.п. дополнительного 24ч возврата после контроля pre-settlement return; non-overlapping 24ч подвыборки положительны. URL: https://doi.org/10.62127/aijmr.2026.v04i04.1493 . **Осторожно:** журнал низкого уровня, 0 цитирований, не peer-review топ-уровня; нет издержек/проскальзывания; нужно независимое подтверждение.
- **Liquidation cascades:** 2026 SSRN 7718598 (account-level evidence from transparent perp market; 82 485 forced closures, $675 млн losses; distance between tiers predicts propagation) и arXiv 2607.27070 / 2608.03616 (seven major BTC liquidation cascades 2022–2025, minute price + 5-min leverage/order flow). Это требует данных ликвидаций/плеча/order flow, **не OHLCV**; на нашем кэше не проверяется. URLs: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7718598 ; https://arxiv.org/pdf/2607.27070

**Почему может работать:** структурный спрос на плечо и ограниченный arbitrage capital; funding — наблюдаемая цена этого спроса. **Риск:** краши, ликвидации, funding sign, counterparty/exchange risk; carry не является безрисковым. **Как проверить:** нужны funding/basis ряды (Binance/Bybit/CME) и perp-цены; проверить cash-and-carry net of fees/funding/borrow и extreme negative funding 24ч; наш `btc_funding_extreme_d1` сейчас вернёт `insufficient` без `funding_history`. **Вывод:** кандидат №1 на добавление данных, но не на текущем OHLCV.

---

### 3.6. Carry в FX (сильные доказательства, но не OHLCV)

**Механизм:** покупать высокодоходные валюты, продавать низкодоходные (forward discount); carry-фактор вознаграждает за глобальный риск.

**Доказательства:**
- **Lustig, Roussanov, Verdelhan (2011), «Common Risk Factors in Currency Markets», RFS 24(11).** «Slope» фактор: высокие процентные ставки грузятся на slope; объясняет большую часть cross-section carry; связан с глобальной волатильностью акций. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1139447
- **Menkhoff et al. (2012)** (см. 3.1): carry и momentum — разные факторы; momentum не коррелирует сильно с carry; после издержек momentum остаётся ~4–7% годовых, carry требует учёта bid-ask/forward points.
- **Ограничение для нас:** в кэше только OHLCV 10 символов; нет процентных ставок/форвардных пунктов/swap-истории. Наш `swap_pct_per_day` — assumption, не исторические ставки. Carry на 10 символах (в основном USD-мажоры + кроссы + золото/DAX/BTC) — слабая cross-section; для честной проверки нужны forward points/ставки. **Вывод:** не топ-5 на текущих данных; добавить в DATASET, если D может достать бесплатные ставки/форварды.

---

### 3.7. Short-term reversal / intraday seasonality

**Доказательства:**
- **Heston, Korajczyk, Sadka (2010), «Intraday Patterns in the Cross-section of Stock Returns», JF 65(4):1369–1407.** Half-hour returns продолжаются на лагах, кратных торговому дню (13, 26, 39… half-hours), эффект держится ≥40 дней; краткосрочный reversal вызван временными liquidity imbalances <1 часа и bid-ask bounce; timing trades может снизить execution costs на effective spread. Это cross-section акций США, не FX/крипта; после издержек и для розницы не является самостоятельной стратегией. URL: https://arxiv.org/abs/1005.3535
- **fxbacktest candlestick/indicators** (см. 3.9): лучшие паттерны/индикаторы дают единицы процентных пунктов против matched random, после спредов почти всё исчезает.
- **Вывод:** short-term reversal как розничная стратегия — в мусор/низкий приоритет; intraday seasonality (half-hour periodicity) — академический факт для cross-section акций, не для наших 10 символов.

---

### 3.8. ORB и практика с цифрами (Zarattini/Aziz; Fetna; Klinger; Yau; Subhani)

Мы уже разобрали Fetna/Klinger/Yau/Subhani в 2.2. Добавим практиков:
- **Zarattini & Aziz (2023), «Can Day Trading Really Be Profitable?» SSRN 4416622** (PDF: https://concretumgroup.com/wp-content/uploads/2026/02/Can-Day-Trading-Really-Be-Profitable.pdf). QQQ, 1 янв 2016 — 17 фев 2023; 5-мин ORB: если первая 5-мин свеча up/down, вход на open второй свечи в ту же сторону; стоп = low/high первой свечи (1R); цель 10R или EoD; риск 1% капитала; max leverage 4×; комиссия $0.0005/акцию; **slippage = 0**. QQQ: total +676%, annual 33%, vol 29%, Sharpe 1.13, MDD 22%; TQQQ: +1 484%, vol 39%, Sharpe 1.19, MDD 28%; alpha 33% net commissions (QQQ), 48% (TQQQ). Нет OOS/holdout, нет предрегистрации, один инструмент, нет проскальзывания, авторы продают курсы/книги. В статье есть sensitivity к стопу/цели: tight stop 5% ATR + EoD на TQQQ даёт 9 350% и alpha 93% — это уже явная подгонка/хрупкость, авторы сами предупреждают о slippage.
- **Zarattini, Aziz, Barbon (2024), «Beat the Market: An Effective Intraday Momentum Strategy for S&P500 ETF (SPY)», SSRN 4824172.** SPY 2007–начало 2024; вход по признаку abnormal demand/supply imbalance, dynamic trailing stops; total +1 985% net costs, annual 19.6%, Sharpe 1.33; extensive tests по vol regimes/gamma/day-of-week; авторы — практики/продавцы курсов; нет независимой репликации/предрегистрации. URL: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4824172
- **Вывод:** ORB-практика с цифрами существует, но методология слабее предрегистрированных исследований; generic ORB не выживает издержки в независимых тестах; исключения (NQ narrow box, Friday QQQ) не переносятся на наши 10 символов без 1-мин данных и не являются надёжными. В мусор как класс; DAX-ORB не отдельный кандидат, а вариант market intraday momentum.

---

### 3.9. Вендорские исследования fxbacktest (полезны как описательная статистика и «что выбросить»)

Все — VENDOR, не peer-review; данные Dukascopy bid-side, 2010–2026, matched random control, same-bar loss, спред включён. Это лучшая доступная публичная проверка розничных TA-семейств, но не заменяет академию.

- **Liquidity grab / sweep** (https://fxbacktest.app/research/liquidity-grab-win-rate/): 20 335 свипов предыдущего дня на 22 инструментах. Confirmed reclaim: 11 990 решённых сделок, win **48.7%** против matched control **49.4%** (n = 288 760), z = −1.60, p = 0.111; ни один asset-class cut не значим; 2 из 22 p < 0.05 в противоположных направлениях, Bonferroni threshold 0.0023 — не проходит. Unconfirmed fade (без reclaim): 18 088 сделок, win **40.9%**, z = −22.30, p < 0.001. At 2R: 30.8% против fair 33.3%, z = −5.61. Вывод: подтверждение убирает большой отрицательный edge, но не создаёт положительный; sweep-fade — в мусор.
- **Candlestick patterns** (https://fxbacktest.app/research/candlestick-pattern-win-rates/): 420 317 сигналов, 28 инструментов, 698 580 баров (113 913 daily + 584 667 4h), 2010–авг 2026, 12 паттернов. Лучший daily — hammer +6.5 п.п. к matched random; большинство <2 п.п.; после реальных спредов **1 из 24** daily pattern×target комбинаций выше breakeven; на 4h **0 из 24**; hammer edge падает до 0.6 п.п. на 4h и не значим; inside bars на 4h бьют random на 99 295 сигналах, но теряют деньги после издержек. No-wick как класс — туда же.
- **Indicators** (https://fxbacktest.app/research/indicator-signal-win-rates/): 1 022 716 сигналов, 93 инструмента, 2010–авг 2026, 14 сетапов (RSI, MACD, golden/death cross, EMA 9/21, Bollinger 2σ, Stochastic, EMA200). Лучший daily — RSI(14) exit oversold at 1:2: **+3.0 п.п.** к matched random; большинство <1 п.п.; golden cross 52.4% против random long 53.0% → **−0.6 п.п.**; random long 51.8% vs random short 46.6% (drift); на 4h edges сжимаются к ~1 п.п.; после спредов **1 из 28** 4h signal×target комбинаций выше breakeven. Donchian/RSI2/EMA pullback/VWAP — в мусор/низкий приоритет.
- **Stop-target hit rates** (https://fxbacktest.app/research/stop-target-hit-rates/): 92 585 сделок, 29 рынков, 16 лет H1, 6 соотношений stop/target. Максимальное отклонение измеренного win rate от математического breakeven — **0.38 п.п.**; 1:1 = 49.93% против 50%; 2×ATR stop vs 1×ATR target = 66.97% win и +0.009R; 1:3 = 25.38% против 25%; до издержек; после спреда все шесть отрицательны. Вывод: соотношение стоп/цель не создаёт edge; широкий стоп меняет форму кривой, не ожидание.
- **London opening range break** (https://fxbacktest.app/research/london-opening-range-break/): 92 947 пробоев, 26 инструментов, 16 лет; диапазон ломается на **99.8%** из 93 105 сессионных дней; follow-through на одну высоту диапазона до возврата через противоположную сторону — **50.3%**; по инструментам 47.6–52.5%; после издержек отрицательно. London ORB — в мусор.
- **London fix month-end** (см. 3.3): не стратегия; 2.71 bp < спреда; использовать как календарь риска (не гнаться за фиксом, не ставить стоп внутрь окна).
- **Index overnight gaps** (см. 3.3): описательная статистика; gap-fill не проверен на P&L после издержек.

---

### 3.10. Myfxbook / MQL5-топы: только механика, не доказательство

Мы **не** используем топы продаж MQL5 Market, CodeBase-рейтинги и Myfxbook-«verified» счета как доказательство edge. Причины:
- **Survivorship/selection:** в топах и на витринах остаются выжившие; убыточные/слитые счета и продукты исчезают; вендоры сами выбирают, какой счет показать; демо/реальные счета без аудита и без полной истории.
- **Martingale/grid/averaging:** «smart recovery», «grid», «hedging», «averaging down» — маскировка мартингейла; высокая win rate и красивая кривая до первого каскада; пользовательские правила прямо запрещают martingale/grid/averaging.
- **Нет OOS, random baseline, издержек:** бэктест с оптимизацией и без спреда/проскальзывания/свопа; короткая live-история; нет контроля multiple testing.
- **Полезны только механики:** как реализован ORB-EA, как считается лот/стоп/цель, как устроен meta-labeling pipeline, как проверять счета (live vs demo, broker, drawdown, recovery spikes). Пример честной статьи на MQL5 — 22274 (отрицательный результат), но это исключение, а не свойство платформы. Публичные MQL5-блоги также описывают survivorship/martingale-маскировку (например, https://www.mql5.com/en/blogs/post/772467 , https://www.mql5.com/en/blogs/post/768904 , https://www.mql5.com/en/blogs/post/772046) — используем как чек-лист механики, не как доказательство.

---

## 4. Что выбросить (по имеющимся свидетельствам)

| Семейство | Свидетельства | Вердикт |
|---|---|---|
| **SMC/ICT: order blocks, FVG, CHoCH/BOS, liquidity sweep fade, liquidity grab** | SSRN 7483658: 0/44 против matched null (BH 352), лучшие 11–12 bp/10д p≥0.23, OOS selected −31 bp; SSRN 7430998 (G10 FX): «no evidence that ICT/SMC concepts work as literally taught»; SSRN 7608245 (gold 1m 2012–2026, pre-registered): timing indistinguishable from zero, rejects 0.01R at 1h; fxbacktest liquidity grab 48.7% vs 49.4% control, unconfirmed 40.9%; GitHub SMC — look-ahead/repaint, no backtest. | **Выбросить как класс.** Отдельные sweep-continuation/CHoCH+FVG fade флаги в 7430998 не проходят DSR и хрупкие; не строить на них. |
| **POC / volume profile retest** | Нет peer-reviewed OOS+net; в нашем реестре 4 гипотезы не прогнаны; POC — описательный инструмент; после издержек нет доказательств. | **Выбросить/не тратить trials**, пока нет внешнего доказательства. |
| **No-wick retest** | fxbacktest candlestick: 1/24 daily комбинаций выше breakeven после спредов, 0/24 на 4h; лучший hammer +6.5 п.п. daily, 0.6 п.п. 4h; наш реестр не прогнан. | **Выбросить.** |
| **Sweep continuation / sweep fade** | fxbacktest liquidity grab: confirmed 48.7% vs 49.4%; unconfirmed 40.9% (z=−22.3); 2R 30.8% vs 33.3%; SSRN 7430998 sweep continuation flags fail DSR. | **Выбросить** (fade — точно; continuation — только как часть market intraday momentum, не как SMC). |
| **Donchian / RSI2 / EMA pullback / VWAP reclaim** | fxbacktest indicators: 1 022 716 сигналов; лучший daily RSI +3.0 п.п.; golden cross −0.6 п.п.; после спредов 1/28 4h комбинаций; наш mtf_validation: h4/h1/m15 EMA pullback OOS −0.058…−0.114R; d1_validation OOS +0.091R на 351 сделке без random baseline и с assumption-издержками — не доказательство. | **Выбросить как класс**; d1_validation перепроверить только с random baseline/DSR, если вообще. |
| **Generic ORB (включая NR4/NR7)** | SSRN 7830140: OOS average loses every market; SSRN 7428398: 0/225; SSRN 7785739: no hypothesis supported; fxbacktest London ORB 50.3% follow-through, negative after costs. Исключения: NQ narrow box (Klinger), Friday QQQ (Subhani, >4× leverage, DD 51%, author interest). | **Выбросить generic.** DAX тестировать только как market intraday momentum; NQ/QQQ исключения — не наши инструменты/данные. |
| **Asian range fade / sweep fade** | fxbacktest: FX reversal 49.4% (z=−1.25, p=0.213); fade 1R −0.193R (t=−31.3), fade 16:00 −0.082R; до спреда 0.007R — монетка; спред 0.201R. | **Выбросить fade.** Follow — только кандидат на проверку (см. топ-5), не «рабочая». |
| **Meta-labeling / triple barrier как источник альфы** | MQL5 22274: accuracy 48%, plain RSI −625 pips, meta −577 pips, meta+size −86 pips; улучшение — механическое сокращение экспозиции; нет random baseline; один символ. | **Не альфа.** Только риск-оверлей после найденного primary edge; не тратить trials как на самостоятельную стратегию. |
| **Volatility-managed как самостоятельная альфа** | Moreira & Muir 2017: +4.9% alpha market, +25% Sharpe; Cederburg et al. 2020: 103 стратегии, 53 vs 50 по Sharpe, 8 значимых, OOS CER/Sharpe обычно ниже; положительно для MOM/ROE/BAB. | **Не самостоятельная альфа.** Использовать как sizing-оверлей к TSMOM/momentum, проверять OOS. |
| **London fix reversal / month-end fix** | fxbacktest: 2.71 bp откат (n=17, t=2.14), но направленного edge нет, 2.71 bp < спреда; авторы: «do not trade the reversal». | **Выбросить как стратегию**; оставить как календарь риска/ликвидности. |
| **Round-number trading на BTC** | Urquhart 2017: >10% цен на 00, но нет значимой закономерности доходности после круглого числа; кластеризация есть, edge нет. | **Выбросить** для BTC; для FX/золота — только прокси-тест низкого приоритета. |
| **Short-term reversal как розничная стратегия** | Heston et al. 2010: эффект cross-section акций, driven by liquidity <1h/bid-ask bounce; timing trades снижает execution costs, не создаёт альфу; fxbacktest indicators/candlesticks — после спредов почти всё исчезает. | **Выбросить/низкий приоритет.** |
| **Martingale/grid/averaging, Myfxbook/MQL5-топы** | Прямой запрет пользователя; survivorship/selection; нет OOS/random/costs; маскировка под «recovery». | **Запрещено/в мусор как доказательство.** |

---

## 5. Кандидаты: механизм → почему может работать → как проверить на наших данных → ожидаемый эффект → риск переобучения

### 5.1. Сводная таблица (сила доказательств × проверяемость)

Шкала 0–5: Evidence = качество/объём/OOS/издержки/независимость; Testability now = на текущем кэше (10 символов, 1h 2y, 1d 6mo, 15m 5d, OHLCV); Testability after D = после 10+ лет D1/H1/M15/M5 (и funding для крипты). Score = Evidence × Testability.

| # | Кандидат | Evidence | Test now | Test after D | Score now | Score after D |
|---|---|---:|---:|---:|---:|---:|
| 1 | Time-series momentum / trend (daily/monthly; H1 short-horizon) | 5 | 4 | 5 | **20** | 25 |
| 2 | Market intraday momentum (last 30 min; DAX/XAU/FX) | 4 | 3 | 5 | 12 | 20 |
| 3 | Overnight/intraday decomposition (DAX/index; session) | 3 | 4 | 5 | 12 | 15 |
| 4 | Asian range follow (USDJPY/EURJPY; vendor) | 2 | 4 | 5 | 8 | 10 |
| 5 | Round-number stop cascade proxy (FX/XAU) | 3 | 2 | 3 | 6 | 9 |
| 6 | Crypto funding/basis carry (incl. extreme negative funding) | 4 | 0 | 5 | 0 | **20** |
| 7 | Volatility-managed overlay (not standalone) | 2 | 5 | 5 | 10 | 10 |
| 8 | FX carry (needs rates/forwards) | 4 | 0 | 3 | 0 | 12 |
| 9 | ORB narrow exception (NQ/QQQ) — not our instruments | 2 | 0 | 1 | 0 | 2 |
| 10 | Short-term reversal / intraday seasonality | 2 | 3 | 4 | 6 | 8 |

**Топ-5 на имплементацию сейчас (по Score now, с учётом честной проверяемости):**
1. **Time-series momentum / trend following** (H1 2y короткий lookback; после D — monthly TSMOM на 10+ годах).
2. **Market intraday momentum** (DAX первый, XAU второй, FX только после проверки; нужна M15/M5 история от D).
3. **Overnight/intraday decomposition** (DAX; лонг-овернайт/интрадей-реверс; нужны 10+ лет D1/H1).
4. **Asian range follow** (USDJPY/EURJPY; вендорское свидетельство, тонкий edge; M15 история от D).
5. **Round-number stop cascade proxy** (FX/XAU; низкая сила на OHLCV; только как дешёвый прокси-тест).
**Вне топ-5, но №1 по добавлению данных:** crypto funding/basis carry (после funding/basis от D — сразу в топ-3 по Score). **Оверлей:** vol targeting к TSMOM/intraday momentum; **не** самостоятельная альфа. **Не строить:** SMC/ICT, POC, no-wick, sweep-fade, generic ORB, Donchian/RSI2/EMA/VWAP, fade азиатского диапазона, London fix reversal, meta-labeling как альфа.

---

### 5.2. Кандидат 1 — Time-series momentum / trend following

- **Механизм:** знак прошлой доходности (1–12 мес. для месячного TSMOM; 24–240 баров для H1-варианта) → long/short; размер ∝ 1/реализованная волатильность; ребаланс.
- **Почему может работать:** under/over-reaction, risk management/hedging, CTA/central bank flows; доказано на 58 фьючерсах (Moskowitz 2012), 67 рынках 1880–2016 (Hurst 2017), FX cross-section (Menkhoff 2012), crypto cross-section (Liu 2022).
- **Как проверить на наших данных:**
  - **Сейчас (H1 2y):** 10 символов; lookback 24/72/168/240 баров; hold 24/72/168; вход open следующего бара; стоп/цель не обязательны — можно vol-scaled position с выходом по времени/знаку; но для совместимости с движком — фиксированный hold и стоп 1.5×ATR14; vol target 10% годовых по trailing 24h/7d realized vol; long/short; издержки `cost_r`; **random baseline**: тот же символ, та же сторона/удержание/стоп, случайный вход в том же окне (composition-matched); все варианты в `TRIALS.csv`; DSR/PBO; OOS walk-forward. Ожидание: 2 года — недостаточная мощность; скорее `insufficient`, чем доказательство.
  - **После D (10+ лет D1/H1):** месячный TSMOM: lookback 1/3/12 мес. (или 21/63/252 торговых дня), ежемесячный ребаланс, vol target 10%, long/short, 10 символов; random baseline; costs (swap 0.2 bp/день assumption; для месячного удержания ~6 bp/мес — учесть); OOS 30% + walk-forward; DSR/PBO; сравнить с Hurst (средний Sharpe ~0.4) и Moskowitz (>1 на 58). Проверить последнее десятилетие отдельно (AQR 2020: слабее из-за меньших движений).
- **Ожидаемый эффект:** диверсифицированный портфель 10 символов: Sharpe ~0.3–0.8 (грубая экстраполяция; на 10 символах хуже, чем на 58/67); на одном инструменте шумно; издержки для месячного TSMOM малы; для H1 короткого TSMOM — существенны (см. 5.1/таблицу 5.6).
- **Риск переобучения:** средний. Не подгонять lookback/hold/vol target под 2 года; зафиксировать 1/3/12 мес. и 24/72/168/240; считать все варианты; DSR/PBO; не менять после OOS. Главный риск — **недостаток данных**, а не переобучение.

### 5.3. Кандидат 2 — Market intraday momentum (last 30 min)

- **Механизм:** r_ROD (от предыдущего закрытия до 30 мин до закрытия) положительно предсказывает last 30 min; причина — hedging demand короткой гаммы/leveraged ETFs/late-informed trading; реверс на следующих днях.
- **Почему может работать:** 60+ фьючерсов 1974–2020 (Baltussen 2021), 16 рынков (Li 2022), SPY 1993–2013 (Gao 2018); но ETF-репликации 2014–2026 net отрицательны (Dead Signals Lab), SPY 2013–2019 t=0.20 (Temperance).
- **Как проверить на наших данных:**
  - **DAX первый:** сессия XETRA 09:00–17:30 CET/CEST (08:00–16:30 UTC зимой, 07:00–15:30 UTC летом — DST-aware); r_ROD = (close 30 мин до закрытия / prev close) − 1; last 30 min = последние 30 минут сессии (16:00–16:30 UTC зимой / 15:00–15:30 UTC летом; для H1-приближения — последний час); вход на open last 30 min в сторону знака r_ROD; выход на close; M15/M5 нужны для точного 30-мин. **Нужна M15/M5 история от D** (сейчас 15m 5d = 171 бар DAX — мало).
  - **XAU второй:** COMEX gold 08:20–13:30 ET (перевести в UTC с учётом DST: 13:20–18:30 UTC зимой / 12:20–17:30 UTC летом); r_ROD от prev close до 30 мин до close; last 30 min; M15/M5.
  - **FX:** currency futures close 14:00 ET (19:00 UTC зимой / 18:00 UTC летом) vs spot 17:00 ET (22:00 UTC зимой / 21:00 UTC летом); проверить оба close; но ожидание net отрицательное (0.34 bp gross vs 1.2 bp cost).
  - Random baseline: тот же инструмент, случайный день/время в том же окне; matched по стороне/волатильности; costs; OOS split (2015–2020 vs 2021–2026); DSR/PBO; все окна/варианты в TRIALS.
- **Ожидаемый эффект:** DAX gross ~2.7 bp/день, cost 0.8 bp → net ~1.9 bp/день (если эффект сохранился); XAU gross ~1.7 bp, cost 0.8 → net ~0.9 bp; FX gross ~0.34 bp, cost 1.2 → отрицательный. Это оценка по Baltussen Table 6/252; реальный эффект может быть меньше после 2020 и из-за H1-приближения.
- **Риск переобучения:** высокий, если перебирать окна/стопы/фильтры; зафиксировать r_ROD и last 30 min, не добавлять фильтры до первого теста; считать все варианты; DSR/PBO; не игнорировать post-2013 decay.

### 5.4. Кандидат 3 — Overnight/intraday decomposition (DAX)

- **Механизм:** overnight (close→open) и intraday (open→close) — разные клиентелы/риск-премии; в индексах overnight положителен, intraday отрицателен; momentum/reversal компоненты.
- **Почему может работать:** Lou 2019 (overnight winner-loser 3.47%/мес, t≈16.6), Liu & Tse 2017 (1999–2014 US ETF/international index futures overnight positive, intraday negative), «Rhythm of the Night» (DAX/Polish blue chips higher returns when closed).
- **Как проверить на наших данных:** DAX H1 2y / D1 6mo; определить close-to-open (overnight) и open-to-close (intraday) по фактическим сессиям (не по 24/7); проверить:
  1. long overnight / flat intraday vs long intraday / flat overnight (long-only tilt);
  2. overnight return → intraday reversal (short intraday после положительной ночи) и overnight momentum;
  3. random baseline по времени; costs: DAX spread 0.8 bp + swap 0.2 bp/день (финансирование overnight ~0.2 bp/день; для long overnight — swap cost); OOS split 2015–2020 / 2021–2026; DSR/PBO.
  Нужны 10+ лет D1/H1 от D (6mo D1 — ничто).
- **Ожидаемый эффект:** премия за ночь может быть несколько bp/день; но это лонг-тилт с crash risk и финансированием; после 2014 может ослабнуть. Проверить, покрывает ли overnight premium swap + spread.
- **Риск переобучения:** средний; не подбирать дни недели/месяцы; зафиксировать overnight/intraday; считать варианты; OOS.

### 5.5. Кандидат 4 — Asian range follow (USDJPY/EURJPY)

- **Механизм:** азиатский диапазон 00:00–06:59 UTC; первый пробой в 07:00–10:59 London; вход в сторону пробоя (stop order на границе); стоп = противоположная сторона диапазона (1R); выход 16:00 London (или 2R/1R). Почему может работать: позиционирование в Tokyo/азиатской сессии, продолжение после London open; вендорские данные: USDJPY +0.103R, EURJPY +0.082R (обе половины положительны), но follow since 2018 +0.013R.
- **Как проверить на наших данных:** M15 (нужна история от D; сейчас 15m 5d только 4 символа); USDJPY, EURJPY, GBPJPY, GBPUSD, EURUSD, AUDUSD, XAUUSD; Asia 00:00–06:59 UTC; break 07:00–10:59 London (DST-aware; в UTC летом/зимой сдвиг — проверить); stop-first; выход 16:00 London; costs: spread+commission (EURUSD 1.2 bp, USDJPY 1.2 bp, EURJPY 1.5 bp, GBPJPY 2.0 bp) + swap if held; random baseline: случайный вход в том же London-окне на другом дне, та же сторона/стоп/выход; split 2010–2017 / 2018–2026; DSR/PBO; все 3 выхода (16:00, 2R, 1R) — 3 trials на пару, считать все.
- **Ожидаемый эффект:** вендор: follow 16:00 +0.029R после спреда (t=3.9), USDJPY +0.103R, EURJPY +0.082R; после добавления комиссии 0.5 bp round-trip (≈0.02–0.03R при диапазоне ~20 bp) остаётся ~0.00R для EURUSD и ~0.05–0.07R для JPY-кроссов; since 2018 +0.013R — тонко. Ожидание: маленький edge или ноль; проверить, не исчезает ли после комиссии/проскальзывания.
- **Риск переобучения:** средний-высокий (выбор пар/выходов post hoc); зафиксировать пары/выходы до теста; вендорское свидетельство не считать доказательством; DSR/PBO; не добавлять фильтры после первого теста.

### 5.6. Кандидат 5 — Round-number stop cascade proxy (FX/XAU)

- **Механизм:** SL-ордера кластеризуются чуть за круглыми числами (00/50); при пересечении уровня SL-поток ускоряет движение (cascade) на часах; TP-ордера на уровне тормозят/разворачивают. Osler SR125/SR150.
- **Как проверить на наших данных (только прокси, без книги ордеров):**
  - Для FX/XAU H1 2y: определить круглые уровни (например, шаг 00/50 для FX, $10/$50 для XAU; для JPY 0.50/1.00); событие = пересечение уровня (close/ high/low) или касание в пределах 0.01%; сравнить форвардные доходности 15 мин/1ч/2ч после пересечения круглого уровня vs произвольного уровня (placebo) с тем же расстоянием; проверить ускорение (|return|) и направление (continuation vs reversal); random baseline = произвольные уровни; costs; multiple testing по уровням/горизонтам; OOS split.
  - **Ограничение:** OHLCV не видит ордера; эффект может быть в 15-мин микроструктуре, а у нас H1; современный рынок и decimalization могли убить эффект; на BTC Urquhart 2017 — нет return pattern. Ожидаемая мощность низкая; это дешёвый прокси-тест, не основной кандидат.
- **Ожидаемый эффект:** Osler: +0.0130% (USDJPY) за 15 мин после круглого vs произвольного; reversal 59.3% vs 54.8%; но 1996–2000; на H1 2024–2026 может быть ~0; после издержек FX 1.2 bp на 15-мин движение ~? может съесть.
- **Риск переобучения:** высокий (выбор шага уровня, окна, горизонта); зафиксировать шаг/горизонт; placebo; считать все варианты; не ожидать чуда.

### 5.7. Кандидат 6 (blocked) — Crypto funding/basis carry

- **Механизм:** cash-and-carry (long spot, short perp/futures) собирает funding/basis; extreme negative funding → последующий 24ч возврат BTC +0.506% (2026); extreme positive — нет эффекта; carry предсказывает краши/ликвидации.
- **Как проверить:** нужны funding/basis ряды + perp/futures цены; проверить:
  1. cash-and-carry net of fees/funding/borrow; Sharpe/DD; 2019–2026; OOS;
  2. extreme negative funding (нижний дециль 180-дневного распределения) → 24ч возврат; extreme positive; random baseline по времени; costs (perp taker/maker, spot fees); ликвидационный риск;
  3. funding sign/swap в нашей модели издержек — сейчас `swap_pct_per_day=0` для BTC spot; для perp нужно добавить funding.
- **Ожидаемый эффект:** BIS: ~10% годовых в среднем, до 60%; Sharpe ~0.59 до издержек; extreme negative funding +0.506%/24ч (низкий журнал); краши/DD могут съесть.
- **Риск переобучения:** средний; главное — данные и режимы (2019–2022 vs 2023–2026), ликвидации; не путать spot taker 20 bp с perp cost.

---

## 6. Данные и издержки: что реально лежит в кэше (проверено)

Путь (read-only): `/root/work/liquidity-desk/var/cache`. Проверено 2027-01-02. **Внимание: фактическая инвентаризация отличается от брифа «1h 2y, 1d 6mo, 15m 5d на 10 символов»:**
- `lock/<SYM>_1h_2y.json`: 10 символов, 1h, 2024-12-16 — 2026-12-15, 4 550 (DAX) — 17 332 (BTCUSD) баров.
- `candles/<SYM>_1d_6mo.json`: **9 символов** (нет GBPJPY; файл `GBPJPY_1d_6mo.json` отсутствует/пуст), 2026-06-23 — 2026-12-25, 128–186 баров.
- `candles/<SYM>_15m_5d.json`: **только 4 символа** (EURUSD 456, XAUUSD 419, BTCUSD 456, DAX 171), 2026-12-14 — 2026-12-18. Для GBPUSD/AUDUSD/USDCHF/USDJPY/EURJPY/GBPJPY файлов нет.
- `f9/<SYM>_5m_1mo.json`: 10 символов, 5m, ~1 месяц (не упомянут в брифе; 2 243–8 642 бара).
- `candles/*_1h_6mo.json`, `*_1h_2mo.json`, `*_1h_1mo.json`, `*_1h_5d.json`: есть более короткие срезы; основной 2-летний H1 — в `lock/`.
- 1h данные: left-labeled (timestamp = open, UTC), медианный шаг 1h; гэпы 108–116 на FX (выходные/праздники; max 55–70h), 505–509 на XAU/DAX (сессии; max 80–136h), 7 на BTC (max 101h); flat-бары (high=low=open=close) 1–157 на символ; последние 20 баров почти без flat (1) — хвостовых «залипших» баров мало, но проверить гигиену нужно (D/S).
- 1d 6mo: 186 баров FX (кроме GBPJPY), 184 BTC, 128 XAU, 132 DAX — **слишком мало** для месячного TSMOM/OOS; к тому же в файлах есть битые выбросы (см. ниже).
- 15m 5d: 5 дней — **недостаточно** ни для intraday momentum, ни для Asian range; нужна история M15/M5 от D.
- 5m 1mo: 10 символов, ~1 месяц — лучше, но всё ещё мало для OOS; можно использовать для проверки harness/тайминга.

**Издержки (config/costs_measured.json, 2027-01-01):** measured=true только BTCUSD (Kraken spread median 2.83 bp? В файле `spread_pct=2.8295292e-05` = 0.283 bp; commission 0.002 = 20 bp round-trip Binance Spot taker; swap 0; slippage 0). FX/XAU/DAX — assumption (spread+commission, swap/day, slippage 0), `measured=false`. Ниже round-trip cost = spread_pct + commission_pct (без swap; swap указан отдельно).

| Символ | 1h 2y баров | 1d 6mo баров | 15m 5d баров | Медиана range 1h, bp | Медиана range 1d (из 1h), bp | Cost round-trip, bp | Cost / range 1h | Cost / range 1d | Swap bp/день |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| EURUSD | 12 345 | 186 | 456 | 8.4 | 50.0 | 1.20 | 14.3% | 2.4% | 0.20 |
| GBPUSD | 12 347 | 186 | 0 | 9.0 | 53.7 | 1.40 | 15.6% | 2.6% | 0.20 |
| AUDUSD | 12 412 | 186 | 0 | 11.7 | 69.0 | 1.50 | 12.9% | 2.2% | 0.20 |
| USDCHF | 12 288 | 186 | 0 | 12.3 | 60.3 | 1.50 | 12.2% | 2.5% | 0.20 |
| USDJPY | 12 259 | 186 | 0 | 12.1 | 62.1 | 1.20 | 10.0% | 1.9% | 0.20 |
| EURJPY | 12 354 | 186 | 0 | 11.0 | 55.0 | 1.50 | 13.6% | 2.7% | 0.20 |
| GBPJPY | 12 353 | 0 | 0 | 12.1 | 56.9 | 2.00 | 16.5% | 3.5% | 0.20 |
| XAUUSD | 11 493 | 128 | 419 | 36.1 | 179.1 | 0.80 | 2.2% | 0.4% | 0.30 |
| DAX | 4 550 | 132 | 171 | 29.8 | 99.2 | 0.80 | 2.7% | 0.8% | 0.20 |
| BTCUSD | 17 332 | 184 | 456 | 44.2 | 285.4 | 20.28 | 45.8% | 7.1% | 0.00 |

**Важно (гигиена данных):** медиана range 1d взята из 1h-баров (агрегация по UTC-дню), потому что `candles/*_1d_6mo.json` содержит явные выбросы/несоответствия:
- EURUSD 1d: 9 баров с range >5× медианы; например 2026-08-28 low 0.99 при open 1.165 (1517 bp), 2026-12-04 high 1.287 при open 1.081 (2008 bp) — очевидные битые фитили/чужие данные.
- USDJPY 1d: медиана 272 bp против 62 bp по 1h-агрегации; например 2026-06-25 high 163.1 low 156.7 при 1h-диапазоне 161.55–161.95 — 1d-файл (провайдер Kraken ZUSDZJPY) не соответствует 1h.
- BTCUSD 1d: 2026-12-03/04 range 1664/2550 bp; 1h BTC 2026-12-04 23:00 — 935 bp (выброс).
- XAUUSD 1h 2026-01-29 15:00 — 766 bp (выброс).
**Вывод:** 1d_6mo и отдельные 1h-бары нельзя использовать без чистки/валидации; таблица 1d — ориентир, не измерение. D/S должны починить/перекачать 1d и проверить выбросы до любых выводов по D1/overnight/TSMOM. 1h-агрегация выглядит разумной, но её тоже нужно проверить на выбросы (BTC/XAU).

**Что это значит для дизайна тестов:**
- **H1 FX:** round-trip cost 1.2–2.0 bp = 10–16.5% медианного часового диапазона. При стопе 1×ATR14 (примерно 10–15 bp) `cost_r` ≈ 0.08–0.20R. Розничные H1-стратегии с edge <0.1R на сделку не могут выжить; это объясняет, почему старые M15/H1 TA-гипотезы убыточны.
- **H1 XAU/DAX:** cost 0.8 bp = 2.2–2.7% часового диапазона; намного дружелюбнее. Здесь есть смысл проверять H1-кандидатов.
- **H1 BTC spot:** 20.28 bp = 45.8% часового диапазона; **intraday BTC на спот-тейкере практически невозможен**. Нужен perp/futures с низкими комиссиями или дневной горизонт; это также важно для crypto carry (не путать spot taker 20 bp с perp cost).
- **D1:** cost 0.4–3.5% дневного диапазона (BTC 7.1%); месячный TSMOM/Overnight — издержки малы; H1 короткий TSMOM — чувствителен. Но 1d-файлы сейчас содержат выбросы (см. выше) — до чистки эти цифры ориентировочные.
- **Swap:** 0.2 bp/день (FX/DAX) = ~6 bp/мес; 0.3 bp/день XAU = ~9 bp/мес. Для overnight/TSMOM учитывать; для внутридневных <1 дня — мал, но в `cost_r` зависит от `days` (проверить, как движок считает holding days).

---

## 7. План проверки (что и в каком порядке)

### Шаг 0 — данные и гигиена (D/S, до любых выводов)
1. D: закрыть пробелы: 10 символов × D1 ≥ 10 лет, H1 ≥ 10 лет (или максимум бесплатного), M15/M5 ≥ 3–5 лет; сейчас 15m 5d только 4 символа, 1d 6mo без GBPJPY.
2. Проверить: left-labeled UTC, гэпы vs нули, flat-бары, weekend/session, DAX session, USDJPY 1d аномалия; не forward-fill volume; same-bar stop-first; random baseline harness (I1).
3. Издержки: измерить FX/XAU/DAX spread/commission/swap (сейчас assumption), slippage хотя бы консервативно; для BTC — отдельно spot vs perp.
4. TRIALS.csv: каждый вариант (включая discard) — до первого прогона; OOS не трогать до фиксации.

### Шаг 1 — TSMOM (первый тест)
- **Сейчас (H1 2y):** предзарегистрировать 4 lookback (24/72/168/240) × 3 hold (24/72/168) = 12 вариантов на 10 символов; vol target 10%; long/short; вход next open; стоп 1.5×ATR14/цель 2R или чистый time exit (выбрать одно до теста; если цель/стоп — same-bar stop-first); random baseline; costs; OOS walk-forward; DSR/PBO. Ожидание: `insufficient`/слабые результаты; цель — проверить harness и отсутствие look-ahead, не «доказать».
- **После D (10+ лет):** месячный TSMOM 1/3/12 мес. на 10 символах, vol target 10%, monthly rebalance; random baseline; costs; OOS 30% + walk-forward; DSR/PBO; отдельно 2015–2026 vs 1880–2014 (по Hurst) и последнее десятилетие (AQR 2020). Ожидание: Sharpe 0.3–0.8 diversified; на 10 символах — широкий CI.

### Шаг 2 — Market intraday momentum (DAX → XAU → FX)
- После D: M15/M5 история DAX ≥ 3–5 лет (сейчас 5 дней). Предзарегистрировать: r_ROD = prev close → 30 мин до close; вход на open last 30 min в сторону знака; выход на close; 1 вариант (без фильтров); затем (отдельные trials) фильтр по волатильности/объёму — но только после базового. Random baseline; costs; split 2015–2020 / 2021–2026; DSR/PBO. Проверить 1h-приближение (last hour) на 2y H1 как отдельный trial, но не смешивать с 30-мин.
- XAU: COMEX session close (13:30 ET) — проверить таймзону/DST; аналогично.
- FX: проверить, но ожидание net отрицательное; если базовый DAX/XAU не проходит — FX не тратить.

### Шаг 3 — Overnight/intraday (DAX)
- После D: 10+ лет DAX D1/H1; предзарегистрировать: overnight = close→open; intraday = open→close; (a) long overnight/flat intraday; (b) overnight sign → intraday reversal; random baseline; costs (spread+swap); OOS; DSR/PBO. Проверить 2015–2026 vs 1999–2014 (Liu & Tse) — decay.

### Шаг 4 — Asian range follow (USDJPY/EURJPY)
- После D: M15 история; предзарегистрировать 3 выхода (16:00, 2R, 1R) × 2 пары = 6 trials; Asia 00:00–06:59 UTC; break 07:00–10:59 London; stop opposite side; costs spread+commission; random baseline; split 2010–2017 / 2018–2026; DSR/PBO. Ожидание: тонкий плюс на JPY-кроссах или ноль; EURUSD — скорее ноль/минус.

### Шаг 5 — Round-number proxy (низкий приоритет)
- H1 2y FX/XAU: предзарегистрировать шаг уровня/горизонт (например, 00/50 FX, $10/$50 XAU; 15 мин/1ч/2ч); crossing vs arbitrary placebo; |return| acceleration и reversal frequency; random baseline; costs; DSR. Ожидание: слабо/ноль; не тратить много trials.

### Шаг 6 — Crypto funding/basis (после данных)
- D: добавить Binance/Bybit/CME funding/basis и perp-цены; проверить extreme negative funding 24ч (0.506%) и cash-and-carry (10% p.a., Sharpe 0.59 pre-cost); costs/liquidations; OOS по режимам. На текущем OHLCV — не запускать (движок вернёт `insufficient`).

### Что не проверять (или только как контроль)
- SMC/ICT, POC, no-wick, sweep-fade, generic ORB, Donchian/RSI2/EMA/VWAP, Asian range fade, London fix reversal, meta-labeling как альфа, vol-managed как альфа, short-term reversal, martingale/grid, Myfxbook/MQL5 tops.
- Vol targeting — только как sizing-оверлей к TSMOM/intraday momentum (отдельный trial: fixed size vs vol target; сравнить net Sharpe/DD; Cederburg et al. 2020 — OOS может не улучшить).
- Meta-labeling — только после найденного primary edge; проверить, улучшает ли sizing/DD OOS; MQL5 22274 — отрицательный пример.

---

## 8. Итог: топ-5 и что проверять первым

**Топ-5 по силе доказательств × проверяемости на наших данных:**
1. **Time-series momentum / trend following** — сильнейшая академическая база (58 фьючерсов, 67 рынков 1880–2016, FX/crypto momentum); тестируется на H1 2y уже сейчас (короткий lookback) и полноценно после D (10+ лет D1/H1). **Проверять первым.**
2. **Market intraday momentum** — сильные данные по 60+ фьючерсам (включая DAX, золото, валютные фьючерсы) 1974–2020; но ETF-репликации после 2013 net отрицательны, а FX на розничных спредах не покрывает издержки; DAX — первый, XAU — второй; нужна M15/M5 история.
3. **Overnight/intraday decomposition (DAX)** — документированная overnight-премия в индексах/фьючерсах (1999–2014), но это лонг-тилт/риск-премия, а не нейтральная альфа; проверить decay и финансирование; нужны 10+ лет.
4. **Asian range follow (USDJPY/EURJPY)** — единственный конкретный cost-inclusive результат на наших символах (вендор: +0.029R, USDJPY +0.103R, EURJPY +0.082R), но без независимой репликации, с decay с 2018 и тонким edge после комиссии; проверить M15, random baseline, комиссию.
5. **Round-number stop cascade proxy (FX/XAU)** — сильный микроструктурный механизм (Osler), но старые/закрытые данные, нет книги ордеров, на BTC — отрицательный результат; только дешёвый прокси-тест низкого приоритета.

**Вне топ-5, но важно:** **crypto funding/basis carry** — сильные доказательства (BIS/Management Science), но на текущем OHLCV не проверяется; после добавления funding/basis — сразу в топ-3 по Score. **Vol targeting** — оверлей, не альфа. **Meta-labeling** — не альфа; только риск-оверлей.

**Что проверять первым и почему:** TSMOM на H1 2y (12 предзарегистрированных вариантов, 10 символов, random baseline, costs, DSR/PBO) — это одновременно (a) проверка самого сильного по доказательствам семейства в доступной на текущих данных форме и (b) проверка harness/random-baseline/look-ahead перед тем, как D отдаст 10+ лет данных. Ожидание: на 2 годах H1 мощность низкая, поэтому честный результат — скорее `insufficient`/широкий CI, а не «работает». Полноценный вывод по TSMOM — только после 10+ лет от D. Второй шаг — DAX market intraday momentum после M15/M5 истории; если DAX не проходит, FX-вариант не тратить (экономика издержек отрицательная).

---

## 9. Источники (URL, дата проверки 2027-01-02)

**Стартовый пакет:**
- SSRN 7483658 (Tangirala, 44 SMC detectors, S&P 500): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7483658 (abstract)
- SSRN 7830140 (Klinger, ORB 29 markets, same-bar ambiguity): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7830140 (abstract)
- Osler SR125: https://www.newyorkfed.org/research/staff_reports/sr125.html ; PDF: https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr125.pdf ; JF 2003: https://onlinelibrary.wiley.com/doi/10.1111/1540-6261.00588
- Osler SR150: https://www.newyorkfed.org/research/staff_reports/sr150.html ; PDF: https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr150.pdf ; JIMF 2005 (ссылка на SR150; DOI не проверялся)
- fxbacktest Asian range: https://fxbacktest.app/research/asian-range-break/ ; backtest: https://fxbacktest.app/asian-range-breakout/ ; research index: https://fxbacktest.app/research/ ; data: https://fxbacktest.app/research/data/
- MQL5 22274: https://www.mql5.com/en/articles/22274
- GitHub SMC: https://github.com/joshyattridge/smart-money-concepts

**Дополнительные ORB/SMC:**
- SSRN 7428398 (Fetna, ORB 225 cells): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7428398
- SSRN 7430998 (Mahadzva, ICT/SMC G10 FX): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7430998
- SSRN 7608245 (Babayans, SMC gold 1m pre-registered): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7608245
- SSRN 7785739 (Yau, NQ ORB pre-registered): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7785739
- SSRN 7589980 (Subhani, Friday ORB QQQ): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7589980
- Zarattini & Aziz 2023: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4416622 ; PDF: https://concretumgroup.com/wp-content/uploads/2026/02/Can-Day-Trading-Really-Be-Profitable.pdf
- Zarattini, Aziz, Barbon 2024: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4824172

**Академия (кандидаты):**
- Moskowitz, Ooi, Pedersen 2012: https://w4.stern.nyu.edu/facdir/lpederse/papers/TimeSeriesMomentum.pdf ; DOI 10.1016/j.jfineco.2011.11.003
- Hurst, Ooi, Pedersen 2017: https://www.aqr.com/-/media/AQR/Documents/Insights/Journal-Article/AQR-JPM-Fall-2017.pdf ; DOI 10.3905/jpm.2017.44.1.015
- AQR «You Can't Always Trend When You Want» 2020: https://www.aqr.com/-/media/AQR/Documents/Journal-Articles/JPM-You-Cant-Always-Trend-When-You-Want.pdf ; DOI 10.3905/jpm.2020.1.133
- Menkhoff, Sarno, Schmeling, Schrimpf 2012 (BIS WP 366): https://bis.org/publications/working-paper-366-currency-momentum-strategies.pdf
- Liu, Tsyvinski, Wu 2022 (NBER w25882): https://nber.org/system/files/working_papers/w25882/w25882.pdf ; DOI 10.1111/jofi.13119
- Gao, Han, Li, Zhou 2018: https://www.sciencedirect.com/science/article/abs/pii/S0304405X18301351
- Baltussen, Da, Lammers, Martens 2021: https://academicweb.nd.edu/~zda/intramom.pdf ; DOI 10.1016/j.jfineco.2021.04.029
- Li, Sakkas, Urquhart 2022: https://centaur.reading.ac.uk/95566/1/Accepted-Version.pdf ; DOI 10.1016/j.finmar.2021.100619
- Shen, Urquhart, Wang 2022 (Bitcoin intraday TSMOM): https://centaur.reading.ac.uk/100181 ; DOI 10.1111/fire.12290
- Wen, Bouri, Xu, Zhao 2022 (crypto intraday): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4080253
- Lou, Polk, Skouras 2019: https://doi.org/10.1016/j.jfineco.2019.03.011 ; PDF: https://researchonline.lse.ac.uk/id/eprint/87481/7/Polk_Tug%20of%20War.pdf
- Liu & Tse 2017: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2921758
- «The Rhythm of the Night» 2020: https://link.springer.com/chapter/10.1007/978-3-030-43078-8_1
- Moreira & Muir 2017: https://www.nber.org/papers/w22208 ; PDF: https://nber.org/system/files/working_papers/w22208/revisions/w22208.rev0.pdf ; DOI 10.1111/jofi.12513
- Cederburg, O'Doherty, Wang, Yan 2020: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3357038 ; PDF: https://www.lehigh.edu/~xuy219/research/COWY.pdf ; DOI 10.1016/j.jfineco.2020.04.015
- Lustig, Roussanov, Verdelhan 2011: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=1139447
- Schmeling, Schrimpf, Todorov 2023 (BIS WP 1087, Crypto carry): https://www.bis.org/publ/work1087.pdf ; Management Science 2026: https://pubsonline.informs.org/doi/10.1287/mnsc.2024.05069
- Memon, Anklesaria-Dalal, Mishra 2026 (extreme funding): https://doi.org/10.62127/aijmr.2026.v04i04.1493
- Liquidation cascades 2026: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7718598 ; https://arxiv.org/pdf/2607.27070
- Heston, Korajczyk, Sadka 2010: https://arxiv.org/abs/1005.3535
- Lallouache & Abergel 2014 (EBS price clustering): https://arxiv.org/html/1307.5440v3
- Urquhart 2017 (Bitcoin price clustering): https://eprints.soton.ac.uk/412873/ ; DOI 10.1016/j.econlet.2017.07.035
- Quantpedia TSMOM (secondary): https://quantpedia.com/strategies/time-series-momentum-effect

**Репликации/критика intraday momentum:**
- Temperance Capital, 19 Nov 2026: https://temperancecapital.substack.com/p/market-intraday-momentum-replicates
- Dead Signals Lab, 2026: https://deadsignalslab.substack.com/p/replication-intraday-momentum-eight
- paperswithbacktest (Gao summary): https://paperswithbacktest.com/strategies/market-intraday-momentum
- MDPI Risks 2024: https://www.mdpi.com/2227-9091/12/11/180
- APAC evidence 2023: https://doi.org/10.1016/j.pacfin.2023.102086

**Вендорские исследования fxbacktest (VENDOR):**
- Liquidity grab: https://fxbacktest.app/research/liquidity-grab-win-rate/
- Candlestick patterns: https://fxbacktest.app/research/candlestick-pattern-win-rates/
- Indicators: https://fxbacktest.app/research/indicator-signal-win-rates/
- Stop-target: https://fxbacktest.app/research/stop-target-hit-rates/
- London opening range: https://fxbacktest.app/research/london-opening-range-break/
- London fix month-end: https://fxbacktest.app/research/london-fix-month-end/
- Index overnight gaps: https://fxbacktest.app/research/index-overnight-gaps/
- Forex volatility by hour / spreads / average daily range: https://fxbacktest.app/research/

**Внутренние (репо, не доказательство):**
- `hypotheses/README.md` — 58 pre-registered гипотез; реестр не прогнан (нет `var/desk_hypotheses.json`).
- `reports/d1_validation.json` — D1 Donchian-20/ATR14: full n=869 avg +0.0584R; OOS n=351 avg +0.0909R; 2× cost +0.0651R; 3× cost +0.0394R; costs assumption; нет random baseline.
- `reports/mtf_validation.json` — h4/h1/m15 EMA pullback OOS avg −0.0582 / −0.1139 / −0.0440R; m15_orb OOS +0.1455R (n=156) — без random baseline, costs assumption, не доказательство.
- `reports/backtest_grid.json` — XAUUSD best params holdout −0.6735R (20 сделок), holdout_ok=false; демонстрирует переобучение.
- `config/costs_measured.json` — measured только BTCUSD; FX/XAU/DAX assumption.

---

## 10. Что осталось непроверенным / ограничения

- SSRN PDFs 7483658 и 7830140 (и 7428398/7430998/7608245/7785739/7589980) не скачались из-за блокировки SSRN; использованы abstract/metadata. Числа из абстрактов, не из таблиц; для 7483658/7830140 этого достаточно для вывода, но полные таблицы издержек/holdout-периодов не проверены.
- Gao 2018 полный PDF не скачан; числа 6.67%/6.19%/1.08/R² 1.6%/OOS 1.4% взяты из ScienceDirect/сниппетов; разбивка по издержкам — из вторичного разбора paperswithbacktest.
- fxbacktest — вендор, не peer-review; данные и методология прозрачны, но независимой репликации нет.
- MQL5 22274 — не peer-review, один символ, только спред, нет random baseline.
- Osler — старые данные (1996–2000), один банк, закрытая книга ордеров; нет OOS-стратегии/издержек.
- Crypto funding/basis — нет данных в кэше; `btc_funding_extreme_d1` вернёт `insufficient`; extreme funding paper — низкий журнал, 0 цитирований.
- Наши данные: 1h 2y (10 символов), 1d 6mo (9 символов, без GBPJPY), 15m 5d (4 символа), 5m 1mo (10 символов, в `f9/`); этого недостаточно для полноценного OOS по большинству кандидатов; издержки FX/XAU/DAX — assumption, slippage=0; 1d_6mo содержит битые выбросы (EURUSD/BTC/USDJPY), 1h — отдельные выбросы (BTC/XAU); нужна гигиена D/S.
- Ни один кандидат не проверялся на наших данных в этом отчёте; это research + pre-registration plan, не результат бэктеста. Следующий шаг — I1/D: данные + random baseline, затем прогон TSMOM.

---

## 11. Итоговая рекомендация Captain'у (одной таблицей)

| Что | Решение |
|---|---|
| SMC/ICT (order blocks, FVG, CHoCH, sweep-fade, liquidity grab) | **Выбросить**; SSRN 7483658/7430998/7608245 + fxbacktest + look-ahead в GitHub SMC. |
| POC, no-wick, Donchian/RSI2/EMA pullback/VWAP, generic ORB, Asian range fade, London fix reversal | **Выбросить** как класс; свидетельства против/нет OOS+net. |
| Meta-labeling как альфа | **Не альфа**; MQL5 22274 — честный отрицательный результат; только риск-оверлей. |
| Vol-managed как альфа | **Не альфа**; Moreira & Muir vs Cederburg 2020; только sizing-оверлей к momentum. |
| Myfxbook/MQL5-топы, martingale/grid/averaging | **В мусор как доказательство**; только механика; запрещено правилами. |
| TSMOM / trend | **Топ-1, проверять первым**; H1 2y сейчас (12 trials), monthly после D (10+ лет). |
| Market intraday momentum | **Топ-2**, DAX → XAU → FX; нужна M15/M5 история; ждать D. |
| Overnight/intraday (DAX) | **Топ-3**; лонг-тилт/риск-премия; нужны 10+ лет; проверить decay/финансирование. |
| Asian range follow (USDJPY/EURJPY) | **Топ-4**; вендорский тонкий edge; M15 + комиссия + random baseline; ожидать ~0–0.07R. |
| Round-number cascade proxy | **Топ-5** низкий приоритет; OHLCV-прокси, без книги ордеров; на BTC отрицательно. |
| Crypto funding/basis carry | **№1 на добавление данных**; после funding/basis — в топ-3; на текущем OHLCV не проверяется. |
| FX carry | **Нужны ставки/форварды**; не на текущем OHLCV; добавить в DATASET. |
