# Моделирование перекрёстка

Запускайте команды из корня репозитория. Подготовка окружения описана в [CONTRIBUTING.md](CONTRIBUTING.md).

## T-24. Показатели по въездам

```sh
uv run python batch_runs.py --seconds 3600 --warmup 300 --seeds 101-110 --tag t24 --no-demand-log
```

Базовый план 42/18/18/3 и множитель 0,95 берутся из `scenario.py`.
Файлы `results/runs_t24.csv` и `results/summary_t24.csv` содержат отдельные прогоны и 95% интервалы для таблицы раздела 3.
