# Лабораторная работа «Перекрёсток»

ИТМО, команда № 2. [Отчёт](report/report.pdf) и [презентация](report/slides.pdf) используют результаты повторного эксперимента при спросе 0,95. [Текст выступления](report/defense.md) рассчитан на защиту до пяти минут.

## Документы

Готовые PDF открываются без установки программ. Исходники итоговых документов находятся в `report/report.typ`, `report/slides.typ` и `report/theme.typ`. Сборка проверена в Typst 0.15.1 с PT Sans. Команды выполняются из корня проекта. Графики берутся из приложенных результатов, заново запускать симуляцию для сборки не нужно.

```sh
typst compile --root . report/report.typ report/report.pdf
typst compile --root . report/slides.typ report/slides.pdf
```

Текст, численные значения в таблицах и выводы зафиксированы для этой серии. Изменение условий опыта потребует сверки с новыми CSV. Старые шаблоны TeX в Git не используются.

## Окружение и тесты

Нужны Python 3.10 или новее и uv. Для обычных запусков можно заменить `uv run python` на Python из окружения с зависимостями проекта.

```sh
uv sync --locked
uv run python -m unittest discover -v
uv run python app.py --port 8000
```

Последняя команда запускает необязательный веб-интерфейс на http://127.0.0.1:8000. Остановите его сочетанием Ctrl+C. Все численные результаты получены пакетно с исходным графом. Время прогона 3600 с, прогрев 300 с, шаг 0,05 с. Обозначение плана в таблицах означает цикл / зелёный NS / зелёный EW. После каждого зелёного всем красный 3 с.

## Единый запуск основной серии

```sh
uv run python -m scripts.recheck --workers 4
```

Команда пересчитывает доверительные интервалы, сетку, поиск, карту, проверку, пик, фазы, Уэбстера и все бонусы. Занимает несколько часов и перезаписывает одноимённые результаты. Для сохранения исходной серии запускайте в отдельной копии. С флагом `--reuse-grid` используется готовая сетка. При неизменной модели поиск четырёх фаз возобновляется из кэша, для полного пересчёта можно перенести каталог `results/recheck/t53` до запуска. Для заданий 1–3 используйте также команды ниже.

## Как воспроизвести таблицы и графики

### Разделы 2–3 и слайд 3

```sh
uv run python -m unittest tests.test_journal_identity
uv run python -m scripts.task_pairs --workers 4
uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 101-110 --demand-scale 0.95 --tag t24 --no-demand-log --workers 4
uv run python batch_runs.py --seconds 30 --warmup 0 --seeds 7 --demand-scale 0.15 --cycle 30 --ns-green 12 --tag manual
```

Пять строк журнала берутся из `results/task_demand_fragment.csv`, проверка совпадения из `task_meta.csv`, результаты по 20 парам из `task_pairs.csv` и `task_summary.csv`. Таблица по въездам использует `summary_t24.csv`, индивидуальные прогоны в `runs_t24.csv`. Контроль с малым спросом применяется только для [ручной проверки](report/task2_cheking.md).

### Раздел 4, рисунок 1 и слайд 4

```sh
uv run python warmup_study.py
uv run python -m scripts.stats_report --workers 4
uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 101-110 --tag t34_pilot --no-demand-log --workers 4
uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 111-120 --tag t34_validation --no-demand-log --workers 4
uv run python -m scripts.sample_size results/runs_t34_pilot.csv results/runs_t34_validation.csv
```

График находится в `report/fig/warmup.png`. Две серии и таблица ДИ хранятся в `results/recheck/runs_t33.csv` и `stats_t33.csv`. Полуширину для задержки на машину определяет последняя команда. В следующих разделах имена файлов указаны относительно `results/recheck/`.

### Раздел 5, рисунок 2, слайды 2 и 5–7

```sh
uv run python batch_runs.py --grid --seconds 3600 --warmup 300 --seeds 201-210 --demand-scale 0.95 --workers 4 --no-demand-log --out results/recheck/grid.csv --summary results/recheck/grid_summary.csv
uv run python -m scripts.accelerated_search --workers 4
uv run python -m scripts.heatmap_objective --workers 4
uv run python -m scripts.holdout --workers 4 --markdown results/recheck/holdout.md
uv run python -m scripts.webster > results/recheck/webster.csv
```

Условия зафиксированы в [предрегистрации](report/task4_preregistration.md), включая отклонение 1 и раздел о повторной серии. Архивные результаты при фактическом спросе 0,9025 в итоговые таблицы не входят. Исправленная сетка `grid.csv` включает 900 прогонов. Методы в `search_t44.csv` считают уникальные запрошенные узлы × 10. Для быстрого повтора по готовым узлам доступен флаг `--reuse-grid` у accelerated_search. Ранги `heatmap_grid.csv` соответствуют порядку выбора с правилом ничьих, рисунок в `heatmap_objective_cycle_share.png`.

Таблицы задержки, очередей и конфликтов получаются в `holdout.md`, исходные данные в `runs_holdout.csv`, `summary_holdout.csv` и `holdout_pairs_holdout.csv`. Динамика очередей по сторонам равна разности полей queue_mean_last_quarter и queue_mean_second_quarter с нужным суффиксом. Число оставшихся машин даёт unfinished_at_T. Для абсолютного максимума базы взять наибольшее max_queue_after_warmup среди строк с cycle = 42. Скрипт Уэбстера сохраняет данные каждой полосы в CSV и выводит Y, L и цикл в stderr.

### Раздел 6 и слайд 8

```sh
uv run python -m scripts.phase_search --out results/recheck/t53 --workers 4 --resume
uv run python -c 'from batch_runs import make_config; from collections import Counter; c=make_config(7,cycle=40,ns_green=18.7,ew_green=15.3,phase_scheme="four_phase"); print(Counter("".join(s for s in "NESW" if c.green(s,1,"straight",k/20)) for k in range(800)))'
```

В `t53/search_summary.csv` строка selected=True отмечает выбор. В `t53/schedule.csv` записаны фактические длительности. Сравнение на SEED 311–320 хранится в `t53/comparison_runs.csv` и `t53/comparison_summary.csv`. Вторая команда проверяет все 800 отсчётов выбранного цикла.

### Раздел 7, рисунки 3–4 и слайд 9

```sh
uv run python -m scripts.fixed_peak --output results/recheck/t62
uv run python -m scripts.peak_experiment --workers 4
```

В `t62.csv` для колонки queue_E берутся средние и максимумы при t < 1200, 1200 ≤ t < 2100 и t ≥ 2100. Рисунки находятся в `t62.png` и `t64/queues.png`. Таблицы сравнения находятся в `t64/runs.csv` и `t64/summary.csv`. Скрипт проверяет совпадение журналов до удаления временных данных. Время восстановления сравнивается только по парам с двумя наблюдаемыми значениями.

### Разделы 8–9 и слайд 10

```sh
uv run python -m scripts.holdout --physics permissive_left --workers 4 --markdown results/recheck/holdout-permissive_left.md
uv run python -m scripts.holdout --physics acceleration --workers 4 --markdown results/recheck/holdout-acceleration.md
uv run python -m scripts.holdout --physics pet --workers 4 --markdown results/recheck/holdout-pet.md
uv run python -m scripts.compare_acceleration > results/recheck/acceleration.txt
```

Для каждой физики используются те же четыре плана и SEED 931–960. Таблицы повторяют формат основной проверки с суффиксом режима. В серии PET сравниваем pet_conflicts и conflicts. Последняя команда также даёт парный интервал разницы между выбранным планом и двумя другими кандидатами.

Сводка на первой странице и численные выводы на слайдах используют те же таблицы. Изменение в процентах равно 100 × (среднее нового режима / среднее контрольного режима − 1). Доверительные интервалы рассчитаны по значениям до округления. Распределение работ приведено в разделе 10 отчёта.
