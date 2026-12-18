# Моделирование перекрёстка

Запускайте команды из корня репозитория. Подготовка окружения описана в [CONTRIBUTING.md](CONTRIBUTING.md).

## T-24. Показатели по въездам

```sh
uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 101-110 --tag t24 --no-demand-log
```

Базовый план 42/18/18/3 и множитель 0,95 берутся из `scenario.py`.
Файлы `results/runs_t24.csv` и `results/summary_t24.csv` содержат отдельные прогоны и 95% интервалы для таблицы раздела 3.

## T-64. Сравнение управления при пике

После T-45 возьмите длительности `BEST_PLAN`, а после T-62 и T-63
выгрузите две серии одной версией симулятора. Для обеих политик используйте
SEED 301–310, `T=3600`, `W=300` и пик E ×1,5 на `[1200, 2100)`.
Задайте `CYCLE`, `NS_GREEN`, `EW_GREEN` и `CLEARANCE` по выбранному плану.
Команды для Bash или Zsh из корня репозитория:

```sh
(
  set -eu
  for policy in fixed adaptive; do
    set --
    if [ "$policy" = adaptive ]; then set -- --controller adaptive; fi
    dir="results/t64_$policy"
    uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 301-310 \
      --cycle "$CYCLE" --ns-green "$NS_GREEN" --ew-green "$EW_GREEN" --clearance "$CLEARANCE" \
      --peak-approach E --peak-start 1200 --peak-end 2100 --peak-factor 1.5 \
      "$@" --out "$dir/runs.csv" --summary "$dir/batch-summary.csv" \
      --timeseries "$dir/timeseries.csv" --demand-log "$dir/demand.csv"
  done
  uv run --with matplotlib python -m scripts.compare_peak
)
```

Скрипт сверяет параметры и побайтно сравнивает журналы спроса. В `results/t64/`
сохраняются секундный график средних очередей по четырём въездам, показатели
отдельных прогонов и таблица средних и парных разностей с 95% ДИ Стьюдента.
Отчёт подхватывает график, таблицу и строку для Таблицы 6 из этой папки.

Накопленная задержка берётся по всем въездам из пакетного прогона на `[W, T]`,
максимум очереди E — по секундным отсчётам от начала пика до `T`.
Время восстановления отсчитывается от 2100 с. Ищем первую секунду после
2100 с, с которой скользящее среднее очереди E за 60 с до конца прогона
остаётся не выше 110% среднего за 1140–1199 с для того же режима и SEED.
Если очередь не восстановилась к `T`, время отсутствует. Среднее и ДИ
показываются по наблюдаемым временам, парный ДИ — по SEED, на которых
восстановились обе политики, с указанием числа таких пар.

## B-2. Ограниченное ускорение при старте

Выполняйте из корня проекта. Достаточно Python 3.10+ и стандартной библиотеки.
Если используете uv, перед командами можно добавить `uv run`.

```sh
python -m unittest -v test_acceleration
python -m scripts.holdout --physics acceleration
```

Вторая команда запускает все 120 прогонов B-2. Скрипт берёт три плана из раздела 5.
Файл перебора не требуется. Таблицы печатаются в терминал, CSV записываются в
`results/` с суффиксом `holdout-acceleration`. Повторный запуск с тем же
суффиксом перезаписывает свои файлы. Для другой серии задайте `--tag`.
Параметр `--workers 4` ограничивает число процессов.

Для контрольной серии T-45 без CSV перебора передайте те же планы явно.
При наличии исходной сетки работает и прежняя команда `python -m scripts.holdout`.

```sh
python -m scripts.holdout --plans 30,13.2,10.8,3 30,14.4,9.6,3 30,15.6,8.4,3
```

Проверка влияния старта на оценку Уэбстера занимает несколько секунд.

```sh
python -m scripts.acceleration_webster
python -m scripts.acceleration_webster --physics acceleration
```

Ускорение выбирается через `--physics acceleration` и в `batch_runs.py`.
Без `--physics` старт мгновенный. Значения `pet` и `permissive_left` включают
свои независимые эксперименты. Пример короткого запуска B-2 вне holdout

```sh
python batch_runs.py --physics acceleration --seeds 101-102 --seconds 60 --warmup 10 --tag b2-check --no-demand-log
```

Подробности и таблицы B-2 приведены в [разделе 5](report/05-accelerated-search.md).

Если оба набора CSV готовы, команда `python -m scripts.compare_acceleration`
сопоставит значения J по SEED, оценит изменение выигрыша относительно базы
и сравнит два других плана с `BEST_PLAN`.
