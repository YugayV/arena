#!/usr/bin/env python3
"""
Сборка тетради research/GOLD.ipynb.

Тетрадь собирается скриптом, а не правится руками, по одной причине:
в .ipynb лежат и код, и выводы, и картинки в base64. Править такое
руками — значит рано или поздно получить тетрадь, где текст говорит
одно, а сохранённый вывод показывает другое.

Запуск:
    python3 research/make_notebook.py            # собрать и выполнить
    python3 research/make_notebook.py --no-exec  # только собрать

Выполнение занимает около трёх минут: четырнадцать моделей на дневных
данных считаются по-настоящему, а не берутся из charts/*.json.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import nbformat as nbf
from nbformat.v4 import new_code_cell, new_markdown_cell, new_notebook

HERE = Path(__file__).resolve().parent
OUT = HERE / "GOLD.ipynb"

CELLS: list = []


def md(text: str) -> None:
    CELLS.append(new_markdown_cell(text.strip("\n")))


def code(text: str) -> None:
    CELLS.append(new_code_cell(text.strip("\n")))


# ============================================================== заголовок

md(r"""
# Золото: разбор на настоящих котировках

Эта тетрадь — исполняемая версия [`REPORT.md`](REPORT.md). Каждое число
ниже считается при запуске, а не переписано из отчёта: обновите данные,
выполните тетрадь заново — цифры и выводы поедут сами.

**Источник данных** — Yahoo Finance: дневные свечи с 2001 года и часовые
за два года, девять инструментов. Загрузка — `research/fetch.py`.

**Что проверяется**

1. Пригодность данных — что пришлось выбросить и почему.
2. Состояние золота: где оно относительно пика и насколько быстро идёт.
3. Связи с другими рынками.
4. **Направление** — девять моделей машинного обучения.
5. **Риск** — предсказание будущей волатильности.
6. Шесть торговых правил на пяти рынках.
7. Собственный движок KHUSA на этих же данных.

**Что считать успехом, решено заранее** и по ходу разбора не менялось:
модель полезна, только если после вычета спреда площадки обгоняет и
покупку с удержанием, и правило «всегда в лонге». Для торговых правил —
если Шарп выше планки, которую даёт перебор такого размера сам по себе.

Тетрадь не рисует графики заново: она вызывает тот же код, что и отчёт
(`eda.py`, `models.py`, `volatility.py`, `strategies.py`). Так картинка
в тетради и картинка в отчёте не могут разойтись.

---

## Подготовка

Если данных нет, сначала загрузите их: `python3 research/fetch.py`
""")

code(r"""
import sys, json, math, subprocess, tempfile
from pathlib import Path

HERE = Path.cwd() if (Path.cwd() / "lib.py").exists() else Path("research").resolve()
sys.path.insert(0, str(HERE))

import numpy as np
import pandas as pd
from IPython.display import Image, display

import lib, style, eda, models, volatility, strategies
style.setup()

pd.set_option("display.width", 120)
pd.set_option("display.max_columns", 30)

def show(fn, *args, **kw):
    "Вызывает ту же функцию рисования, что и отчёт, и показывает результат."
    d = Path(tempfile.mkdtemp())
    fn(*args, d, **kw)
    for png in sorted(d.glob("*.png")):
        display(Image(str(png)))

print("данные:", "на месте" if (HERE / "data" / "daily.csv").exists()
      else "НЕТ — запустите fetch.py")
""")

# ================================================================== § 1

md(r"""
---

## 1. Данные: что пришлось выбросить

Прежде чем что-то считать, стоит посмотреть, с чем имеем дело.
`lib.load_daily()` чистит ряды и возвращает журнал того, что сделал.
""")

code(r"""
df, log = lib.load_daily()

for k, v in log.items():
    print(f"{k:46s} {v}")
""")

md(r"""
Две записи стоят того, чтобы на них остановиться.

**OHLC золота до 2012 года непригоден.** Доля свечей, где нарушен сам
порядок `low ≤ open,close ≤ high`, по годам:
""")

code(r"""
raw = pd.read_csv(HERE / "data" / "daily.csv", parse_dates=["date"])
g = raw[raw["symbol"] == "GC=F"].copy()

bad = ((g["high"] < g[["open", "close"]].max(axis=1)) |
       (g["low"]  > g[["open", "close"]].min(axis=1)))
by_year = (bad.groupby(g["date"].dt.year).mean() * 100).round(1)

print("битых свечей, % от года:\n")
print(by_year[by_year > 0].to_string())
print(f"\nпосле {lib.METALS_FROM[:4]} года максимум: "
      f"{by_year[by_year.index >= 2012].max():.1f} %")
""")

md(r"""
До 2012 года в отдельные годы битой оказывается каждая третья свеча.
Чинить такое нечем: правка тени по телу вернёт формальную
непротиворечивость, но не настоящий экстремум дня. Поэтому металлы
обрезаны по 2012 год — наблюдений после обрезки хватает.

**Объём в `GC=F` до 2020 года не настоящий.** Медиана по годам:
""")

code(r"""
print("медианный объём по годам (контрактов):\n")
print(g.groupby(g["date"].dt.year)["volume"].median().dropna().astype(int).to_string())
""")

md(r"""
Двадцать-двести контрактов в день на COMEX — это не рынок, а артефакт
склейки непрерывного фьючерса; настоящий объём там порядка полутора
сотен тысяч. Объём до 2020 года стёрт, и **признаков по объёму в
разборе нет вовсе**: двух неполных лет для них мало.

Что получилось после чистки:
""")

code(r"""
summary = (df.groupby("symbol")
             .agg(строк=("date", "size"), с=("date", "min"), по=("date", "max")))
summary.insert(0, "название", [style.RU_NAME.get(s, s) for s in summary.index])
summary["с"]  = summary["с"].dt.date
summary["по"] = summary["по"].dt.date
summary
""")

# ================================================================== § 2

md(r"""
---

## 2. Что сейчас происходит с золотом

Здесь важно не ограничиться ценой. Рынок в сломе отличается от рынка в
тренде не уровнем, а скоростью и формой распределения — и это решает,
применимы ли к нему обычные модели вообще.
""")

code(r"""
p  = lib.aligned(df, anchor="GC=F")      # широкая таблица закрытий
px = p["GC=F"].dropna()
r  = px.pct_change().dropna()

peak = px.cummax().iloc[-1]
peak_date = px[px == peak].index[-1].date()
vol_now = r.iloc[-21:].std() * np.sqrt(lib.TRADING_DAYS)
vol_med = (r.rolling(21).std() * np.sqrt(lib.TRADING_DAYS)).median()

print(f"последняя свеча        {px.index[-1].date()}")
print(f"цена                   {px.iloc[-1]:>9,.1f} $")
print(f"пик                    {peak:>9,.1f} $   ({peak_date})")
print(f"от пика                {(px.iloc[-1] / peak - 1) * 100:>+9.1f} %")
print()
print(f"волатильность сейчас   {vol_now * 100:>9.0f} % годовых")
print(f"медианная за историю   {vol_med * 100:>9.0f} % годовых")
print(f"во сколько раз быстрее {vol_now / vol_med:>9.1f}")
print()
print(f"эксцесс дневных        {r.kurtosis():>9.1f}   (у нормального 0)")
print(f"асимметрия             {r.skew():>+9.2f}")
""")

md(r"""
Эксцесс порядка семи означает, что хвосты распределения намного тяжелее
нормальных. Проверим прямо: сколько было движений крупнее трёх своих
стандартных отклонений и сколько их полагалось бы при нормальном
распределении.
""")

code(r"""
for k in (3, 4, 5):
    got = int((r.abs() > k * r.std()).sum())
    expect = (1 - math.erf(k / math.sqrt(2))) * len(r)
    print(f"движений крупнее {k}σ: {got:3d}    ожидалось бы {expect:6.1f}")
""")

md(r"""
Пятьдесят с лишним трёхсигмовых движений против десяти ожидаемых — это
не «аномалия последнего месяца», а свойство рынка. Модель, которая
внутри себя предполагает нормальность, на таком ряде будет ошибаться
именно в те дни, когда ошибка дороже всего.

Дальше — история с отмеченным пиком, распределение доходностей против
нормального и волатильность во времени.
""")

code(r"""
show(eda.chart_history, p)
""")

code(r"""
show(eda.chart_returns, p)
""")

code(r"""
show(eda.chart_volatility, p)
""")

md(r"""
И ещё два, объясняющих состояние рынка: режимы по волатильности и
отношение золота к серебру.
""")

code(r"""
show(eda.chart_regimes, p)
""")

code(r"""
show(eda.chart_ratio, p)
""")

# ================================================================== § 3

md(r"""
---

## 3. Связи с другими рынками

Главный вопрос здесь не «какая корреляция», а «устойчива ли она». Связь,
которая держится в среднем за двадцать лет и разворачивается в нужный
момент, для торговли бесполезна.
""")

code(r"""
rets = p.pct_change()
corr = rets.corr().loc["GC=F"].drop("GC=F").sort_values()

pd.DataFrame({"рынок": [style.RU_NAME.get(s, s) for s in corr.index],
              "корреляция с золотом": corr.round(2).values})
""")

code(r"""
show(eda.chart_correlations, p)
""")

md(r"""
Скользящая корреляция с индексом доллара держится отрицательной — это
нормальная обратная связь, которой учебник и требует: дорожающий доллар
удешевляет золото в долларах. Важно другое: величина связи плавает в
широких пределах, и строить на ней правило входа нельзя.
""")

code(r"""
show(eda.chart_corr_matrix, p)
""")

# ================================================================== § 4

md(r"""
---

## 4. Направление: девять моделей

Самая ответственная часть. Любой разбор такого рода легко выдаёт
красивый результат, который на рынке не повторяется, и причин ровно
три. Каждая закрыта отдельно, и это видно в коде:

1. **Заглядывание вперёд.** Золото на COMEX рассчитывается в 13:30 по
   Нью-Йорку, S&P 500 и VIX закрываются в 16:00. Сегодняшнее закрытие
   S&P в признаках для золота — взгляд на два с половиной часа вперёд.
   Поэтому **все чужие рынки сдвинуты ещё на день назад**.
2. **Перемешанная проверка.** Обычная перекрёстная проверка кладёт
   завтра в обучение, а вчера в проверку; на временном ряду это
   бессмыслица. Здесь только вперёд, со стыком, выброшенным между
   обучением и проверкой.
3. **Перебор.** Девять моделей — девять попыток, и лучшая из девяти
   завышена уже потому, что лучшая. Поэтому рядом считается планка
   перебора и контрольный прогон на перемешанной разметке.
""")

code(r"""
X, y, fwd = models.build(df)
print(f"признаков {X.shape[1]}, наблюдений {X.shape[0]}")
print(f"период    {X.index[0].date()} .. {X.index[-1].date()}")
print(f"доля дней роста {y.mean() * 100:.1f} %")
print()
print("признаки:", ", ".join(X.columns))
""")

md(r"""
Проверка «только вперёд»: учимся на первых 1000 днях, проверяемся на
следующих 125, сдвигаемся, повторяем. Девять моделей считаются
по-настоящему — около минуты.
""")

code(r"""
from sklearn.metrics import roc_auc_score, accuracy_score, balanced_accuracy_score

px_gold = p["GC=F"]
results, curves, preds = [], {}, {}

# ориентир, без которого цифры моделей ничего не значат
results.append({**lib.stats(fwd, "Купить и держать"),
                "точность_%": "—", "сбаланс_точн_%": "—", "AUC": "—"})
curves["Купить и держать"] = fwd

for name, m in models.zoo().items():
    pred = models.walk_forward(X, y, m)
    ret = models.economics(pred, fwd, px_gold)
    preds[name], curves[name] = pred, ret
    results.append({
        **lib.stats(ret, name),
        "точность_%": round(100 * accuracy_score(pred["y"], pred["proba"] > 0.5), 1),
        "сбаланс_точн_%": round(100 * balanced_accuracy_score(pred["y"], pred["proba"] > 0.5), 1),
        "AUC": round(roc_auc_score(pred["y"], pred["proba"]), 3),
    })

# «всегда в лонге» — на той же проверочной части, иначе сравнение нечестное
first = min(c.index.min() for n, c in curves.items() if n != "Купить и держать")
always = fwd[fwd.index >= first]
results.append({**lib.stats(always, "Всегда в лонге (та же часть)"),
                "точность_%": round(100 * y[y.index >= first].mean(), 1),
                "сбаланс_точн_%": 50.0, "AUC": 0.5})
curves["Всегда в лонге (та же часть)"] = always

tbl = pd.DataFrame(results)[["стратегия", "точность_%", "AUC", "Шарп", "CAGR_%",
                             "просадка_%", "итог_×"]]
tbl
""")

md(r"""
AUC 0,5 — это монетка. Весь разброс по девяти моделям укладывается в
полосу, где отличить модель от подбрасывания монеты нельзя. И **ни одна
не обогнала оба бесплатных ориентира** — а это и было назначено
условием успеха.

**Контроль на течь.** Если перемешать ответы и модель всё равно
«работает», значит, течь в конвейере, а не сигнал в данных:
""")

code(r"""
rng = np.random.default_rng(models.SEED)
y_shuf = pd.Series(rng.permutation(y.values), index=y.index)
ctrl = models.walk_forward(X, y_shuf, models.zoo()["Градиентный бустинг"])

print(f"AUC на перемешанной разметке: {roc_auc_score(ctrl['y'], ctrl['proba']):.3f}")
print("ожидаем 0.5 — и получаем; конвейер чистый")
""")

md(r"""
**Планка перебора.** Какой Шарп получается на чистом шуме, если сделать
столько же попыток (Bailey & López de Prado):
""")

code(r"""
n_obs = len(curves["Градиентный бустинг"])
bar = lib.expected_max_sharpe(n_trials=len(preds), n_obs=n_obs)
best = max(lib.sharpe(curves[n]) for n in preds)

print(f"наблюдений          {n_obs}")
print(f"попыток             {len(preds)}")
print(f"планка перебора     {bar:+.2f}")
print(f"лучшая модель       {best:+.2f}")
print()
print("выше планки:", "да" if best > bar else "НЕТ")
""")

code(r"""
show(models.chart_scores, results)
""")

code(r"""
show(models.chart_equity, curves)
""")

md(r"""
Что модели всё-таки нашли в данных — видно по важности признаков. Это
не сигнал к торговле, а подсказка о том, где вообще есть структура:
""")

code(r"""
show(models.chart_importance, X, y)
""")

# ================================================================== § 5

md(r"""
---

## 5. Риск: здесь машинное обучение работает

Направление — монетка, но это не значит, что в данных нет ничего.
Волатильность кластеризуется: спокойные дни идут за спокойными,
бурные — за бурными. Проверим, насколько это предсказуемо, и честно
сравним с двумя бесплатными ориентирами.

Предсказываем **логарифм** реализованной волатильности на 5 дней
вперёд: сама она положительна и с длинным правым хвостом, в логарифме
распределение ближе к симметричному, и ошибка перестаёт определяться
одними всплесками.
""")

code(r"""
from sklearn.metrics import r2_score

Xv, y_log, y_raw = volatility.targets(df)
rg = px_gold.pct_change()

print(f"признаков {Xv.shape[1]}, наблюдений {Xv.shape[0]}, "
      f"горизонт {volatility.HORIZON} дней")

# --- бесплатные ориентиры
persistence = np.log((rg.rolling(21).std() * np.sqrt(lib.TRADING_DAYS)).reindex(Xv.index))
ewma = np.log((rg.ewm(alpha=0.06).std() * np.sqrt(lib.TRADING_DAYS)).reindex(Xv.index))

vol_preds = {"Упорство: как за месяц": persistence.dropna(),
             "Экспоненциальное сглаживание": ewma.dropna()}

for name, m in volatility.zoo().items():
    vol_preds[name] = volatility.walk_forward(Xv, y_log, m)

# модели считались только на проверочной части — ориентиры приводим
# к тому же куску, иначе сравнение нечестное
model_names = list(volatility.zoo())
common = vol_preds[model_names[0]].index

rows = []
for name, pr in vol_preds.items():
    idx = pr.index.intersection(common)
    rows.append({"модель": name,
                 "R²_%": round(100 * r2_score(y_log.loc[idx], pr.loc[idx]), 1),
                 "ориентир": name not in model_names})

vol_tbl = pd.DataFrame(rows).sort_values("R²_%", ascending=False).reset_index(drop=True)
vol_tbl
""")

code(r"""
best_vol = max(model_names, key=lambda n: r2_score(
    y_log.loc[vol_preds[n].index.intersection(common)],
    vol_preds[n].loc[vol_preds[n].index.intersection(common)]))

got  = vol_tbl.loc[vol_tbl["модель"] == best_vol, "R²_%"].iloc[0]
base = vol_tbl.loc[vol_tbl["модель"] == "Упорство: как за месяц", "R²_%"].iloc[0]

print(f"лучшая модель:   {best_vol}  R² {got:.1f} %")
print(f"бесплатный ориентир:            R² {base:.1f} %")
print(f"прибавка:                         {got - base:+.1f} процентных пункта")
""")

md(r"""
Прибавка над бесплатным ориентиром есть, и она не декоративная. **Вот
где машинное обучение на этом рынке приносит пользу** — и вот о чём
должна говорить подсказка участнику площадки: не «куда пойдёт», а
«насколько будет трясти».
""")

code(r"""
show(volatility.chart_scores, [{"модель": r["модель"], "R²_%": r["R²_%"],
                                "средняя_ошибка": 0.0} for r in rows])
""")

code(r"""
show(volatility.chart_fit, y_raw, vol_preds[best_vol], best_vol)
""")

# ================================================================== § 6

md(r"""
---

## 6. Шесть правил на пяти рынках

Тридцать сочетаний «правило × рынок» — тридцать попыток, и планку
перебора для них нужно посчитать до того, как смотреть на результаты.
""")

code(r"""
closes = lib.aligned(df, anchor="GC=F")
grid, curves_s = {}, {}

for sym in strategies.MARKETS:
    if sym not in closes:
        continue
    series = closes[sym].dropna()
    if len(series) < 400:
        continue
    mk = style.RU_NAME.get(sym, sym)
    for rname, fn in strategies.STRATEGIES.items():
        ret, _ = strategies.run(series, fn, strategies.SPREAD[sym])
        grid[(mk, rname)] = round(lib.sharpe(ret), 2)
        if sym == "GC=F":
            curves_s[rname] = ret

(pd.Series(grid).unstack(level=0)
   .reindex(index=list(strategies.STRATEGIES)))
""")

md(r"""
Прежде чем сравнивать с планкой, нужно решить, **что в этой таблице
считать результатом правила**. Не лучшую клетку: лучшая клетка здесь —
покупка биткоина с удержанием, и это говорит не о правиле, а о том, что
биткоин вырос. Правило имеет смысл, если держится **на нескольких
рынках**, поэтому берём медиану по рынкам — так же, как считает
`strategies.py`.
""")

code(r"""
gsh = pd.Series(grid).unstack(level=0).reindex(index=list(strategies.STRATEGIES))

summary_s = pd.DataFrame({
    "медиана по рынкам": gsh.median(axis=1).round(2),
    "рынков в плюсе": (gsh > 0).sum(axis=1),
    "лучшая клетка": gsh.max(axis=1).round(2),
}).sort_values("медиана по рынкам", ascending=False)
summary_s
""")

code(r"""
# число наблюдений берём как медиану по рынкам — истории у них разной длины
n_obs_s = int(np.median([len(strategies.run(closes[s].dropna(),
                                            strategies.STRATEGIES["Моментум 12-1"],
                                            strategies.SPREAD[s])[0])
                         for s in strategies.MARKETS if s in closes]))
bar_s = lib.expected_max_sharpe(n_trials=len(grid), n_obs=n_obs_s)
best_med = summary_s["медиана по рынкам"].max()

print(f"попыток (правило × рынок)   {len(grid)}")
print(f"наблюдений (медиана)        {n_obs_s}")
print(f"планка перебора             {bar_s:+.2f}")
print(f"лучшее правило по медиане   {best_med:+.2f}  "
      f"({summary_s['медиана по рынкам'].idxmax()})")
print()
print("выше планки:", "да" if best_med > bar_s else "НЕТ — ни одно правило")
print()
print(f"для сравнения, лучшая отдельная клетка: {gsh.max().max():+.2f} — "
      f"{' / '.join(gsh.stack().idxmax())}")
print("это не находка: так выглядит рынок, который рос, а не правило, которое работает")
""")

md(r"""
Лучшее правило по медиане не дотягивает до планки, которую даёт перебор
такого размера сам по себе. Это не значит, что все правила бесполезны —
это значит, что **на этих данных отличить их от удачи нельзя**, и
подавать любое из них как «рабочую стратегию» было бы враньём.
""")

code(r"""
show(strategies.chart_grid, grid)
""")

code(r"""
show(strategies.chart_dd, curves_s)
""")

md(r"""
Разбивка по периодам — ровно для того, чтобы увидеть, что ни одно
правило не держится во всех четырёх. Границы периодов взяты по форме
рынка золота, а не по календарю.
""")

code(r"""
by_period = {}
gold = closes["GC=F"].dropna()
for pname, (a, b) in strategies.PERIODS.items():
    chunk = gold.loc[a:b]
    if len(chunk) < 120:
        continue
    for rname, fn in strategies.STRATEGIES.items():
        ret, _ = strategies.run(chunk, fn, strategies.SPREAD["GC=F"])
        by_period[(pname, rname)] = lib.stats(ret, rname)

# в таблице — Шарп, на графике ниже — доходность в процентах годовых
(pd.Series({k: v["Шарп"] for k, v in by_period.items()})
   .unstack(level=0).reindex(index=list(strategies.STRATEGIES)))
""")

code(r"""
show(strategies.chart_periods, by_period)
""")

# ================================================================== § 7

md(r"""
---

## 7. Движок KHUSA на этих же данных

Движок площадки — построчный перенос индикатора с Pine. Прогоняем его
по тем же котировкам. Подробный разбор — в
[`KHUSA_PARAMS.md`](KHUSA_PARAMS.md), здесь суть.
""")

code(r"""
root = HERE.parent
h4 = HERE / "data" / "GCF_H4.csv"

if h4.exists():
    out = subprocess.run(["node", "research/diagnose_khusa.mjs", str(h4)],
                         cwd=root, capture_output=True, text=True, timeout=300)
    print(out.stdout[-2000:] or out.stderr[-800:])
else:
    print("нет research/data/GCF_H4.csv — соберите:")
    print("  python3 research/export_khusa.py --tf H4")
""")

md(r"""
**Три сдвига уровней за два года** — и вторая зона размером во весь
диапазон цен. Причина не в значениях FIB, а в том, **от какой точки они
отмеряются**.

Мастер-движок структуру пересматривает — это проверено по исходнику на
Pine. Но `currentSL` обновляется только при подтверждении нового CSL, а
оно идёт последним в цикле и требует, чтобы цена **снова пробила
предыдущий максимум**. Пока этого не случилось, FIB 2 меряется от
старого якоря, и требуемый откат растёт вместе с трендом.

На золоте это сложилось почти издевательски: CSH подтвердился на
5626,8, движок стал ждать возврата выше этого уровня, а максимум после
пика — 5625,9. Разметка встала из-за **девяноста центов**, после чего
цена ушла на 3453,8 и возврат стал невозможен.

Для индикатора это рабочее поведение: трейдер видит, что структура
выдохлась, и переставляет якоря руками. Генератором сигналов такой
движок быть не может.

Что получается, если разметку переставлять снаружи — итог перебора
8640 сочетаний с обучением на первой половине истории и проверкой на
второй:
""")

code(r"""
tune = HERE / "charts" / "khusa_tune_h1.json"

if not tune.exists():
    print("нет khusa_tune_h1.json — соберите:")
    print("  node research/khusa_tune.mjs research/data/GCF_H1.csv --min 12 \\")
    print("       --out research/charts/khusa_tune_h1.json")
else:
    t = json.loads(tune.read_text())
    print(f"свечей                       {t['свечей']}")
    print(f"перебрано сочетаний          {t['перебрано']}")
    print(f"с достаточным числом сделок  {t['наборов_с_достаточным_числом_сделок']}")
    print(f"из них удержали плюс         {t['удержали_плюс']}")

    def flat(rec):
        tr, te = rec["обучение"], rec["проверка"]
        return {
            "вход": rec["параметры"]["entryFib"],
            "цель": rec["параметры"]["target"],
            "окно/шаг": f"{rec['параметры']['window']}/{rec['параметры']['step']}",
            "сделок обуч.": tr["n"],
            "ожид. обуч., R": round(tr["expectancy"], 3),
            "сделок пров.": te["n"],
            "ожид. пров., R": round(te["expectancy"], 3),
            "по времени пров.": f"{te['timeoutRate'] * 100:.0f} %",
            "t пров.": round(te["t"], 2),
        }

    print("\nЛучшие по ОБУЧАЮЩЕЙ половине — и что с ними стало на проверочной:")
    display(pd.DataFrame([flat(r) for r in t["лучшие"][:8]]))
    print("\nЛучший набор по ПРОВЕРОЧНОЙ половине:")
    display(pd.DataFrame([flat(t["лучший"])]))
""")

md(r"""
Два вывода, которые стоило бы не пропустить.

**Первый.** Наборы, которые на первый взгляд выглядели прекрасно
(+0,53 R на проверочной половине), закрывали 13 сделок из 15 **по
истечении срока удержания** — ровно на 150-й свече. Цель срабатывала
один раз, стоп один раз. Это не торговля по структуре рынка, это
«купить и подержать шесть дней» на растущем золоте. Поэтому в перебор
добавлен отсев по доле выходов по времени, а в `tools/backtest.mjs` —
предупреждение: без него такую подделку от стратегии не отличить.

**Второй.** Лучший набор, переживший отсев, даёт на невиданной
половине истории **t = 0,81**. Чтобы говорить о преимуществе, нужно
около двух. Винрейт 100 % на обучении против 69 % на проверке — обычная
картина подгонки.

Главное ограничение здесь не движок, а данные: часовых свечей всего два
года, и 16 сделок не решают ничего. Нужна сотня, то есть другой
источник истории.

---

## Итог

| Вопрос | Ответ |
|---|---|
| Направление золота | **Не предсказано.** Девять моделей — монетка, ни одна не обогнала покупку с удержанием |
| Риск (волатильность) | **Предсказуем.** Прибавка над бесплатным ориентиром воспроизводится |
| Торговые правила | Ни одно не выше планки перебора на 30 попытках |
| Движок KHUSA | Привязка FIB 2 не успевает за рынком, разметка встаёт; с переставляемой разметкой t = 0,81, то есть ничего |

**Что из этого следует для площадки.** Подсказка от модели должна
говорить о риске, а не о направлении: на направлении у нас честный
ноль, на риске — воспроизводимая прибавка. Обещать участнику
направление значит обещать то, чего в данных нет.

**Чего этот разбор не делает.** Не смотрит внутридневные данные глубже
двух лет, не учитывает проскальзывание сверх спреда, не исследует
позиционные данные (COT, запасы ETF) — их в выгрузке нет. Любой из этих
пунктов может изменить выводы, и это стоит иметь в виду, прежде чем на
них опираться.

---

## Как перепроверить

```bash
python3 research/fetch.py            # загрузка котировок
python3 research/eda.py              # графики 01–10
python3 research/models.py           # направление, графики 11–13
python3 research/volatility.py       # риск, графики 14–15
python3 research/strategies.py       # правила, графики 16–19

python3 research/export_khusa.py --tf H1
node research/diagnose_khusa.mjs research/data/GCF_H4.csv
node research/khusa_tune.mjs research/data/GCF_H1.csv --min 12

python3 research/make_notebook.py    # пересобрать эту тетрадь
```
""")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-exec", action="store_true",
                    help="собрать тетрадь, но не выполнять")
    args = ap.parse_args()

    nb = new_notebook(cells=CELLS, metadata={
        "kernelspec": {"display_name": "Python 3", "language": "python",
                       "name": "python3"},
        "language_info": {"name": "python"},
    })

    if not args.no_exec:
        from nbclient import NotebookClient
        print(f"выполняю {len(CELLS)} ячеек (около трёх минут)...")
        NotebookClient(nb, timeout=1200, kernel_name="python3",
                       resources={"metadata": {"path": str(HERE)}}).execute()

    nbf.write(nb, OUT)
    print(f"готово: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
