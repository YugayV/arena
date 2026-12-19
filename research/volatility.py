#!/usr/bin/env python3
"""
Предсказание риска вместо направления.

Запуск: python3 research/volatility.py

Зачем это вообще. Проверка моделей на знаке дня дала ровно монетку: AUC
около 0,51 у всех девяти. Но разведка показала и другое — у РАЗМАХА
движений память есть, автокорреляция |изменений| держится десятками
дней. Значит, предсказуемая величина на этом рынке существует, просто
это не направление, а риск.

Разница не академическая. Зная завтрашний риск, нельзя сказать, куда
пойдёт цена, зато можно заранее решить, каким объёмом входить. Это
прямо влияет на результат: при постоянном проценте риска на сделку
объём обязан падать втрое, когда волатильность утроилась, иначе
участник незаметно для себя начинает рисковать втрое больше.

Планка здесь строгая: мало обогнать ноль, надо обогнать упорство —
правило «завтра будет как за последний месяц». Оно бесплатное, и
модель, которая его не бьёт, не нужна.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.neighbors import KNeighborsRegressor
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

import lib
import style
from models import GOLD, build

HORIZON = 5          # на сколько дней вперёд считаем риск
SEED = 7


def targets(df: pd.DataFrame, symbol: str = GOLD) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """
    Признаки те же, что и для знака, а разметка — будущий размах.

    Берём логарифм волатильности: сама она положительна и с длинным
    правым хвостом, в логарифме распределение гораздо ближе к
    симметричному, и ошибка перестаёт определяться одними всплесками.
    """
    X, _, _ = build(df, symbol)
    px = lib.aligned(df, anchor=symbol)[symbol]
    r = px.pct_change()

    fut = r.shift(-1).rolling(HORIZON).std().shift(-(HORIZON - 1))
    fut = fut * np.sqrt(lib.TRADING_DAYS)

    ok = X.index.intersection(fut.dropna().index)
    return X.loc[ok], np.log(fut.loc[ok]), fut.loc[ok]


def zoo(seed: int = SEED) -> dict:
    def scaled(est):
        return Pipeline([("s", StandardScaler()), ("m", est)])
    return {
        "Гребневая регрессия": scaled(Ridge(alpha=10.0)),
        "Случайный лес": RandomForestRegressor(
            n_estimators=300, max_depth=7, min_samples_leaf=25,
            random_state=seed, n_jobs=-1),
        "Градиентный бустинг": HistGradientBoostingRegressor(
            max_depth=3, max_iter=250, learning_rate=0.05,
            min_samples_leaf=25, random_state=seed),
        "Ближайшие соседи": scaled(KNeighborsRegressor(n_neighbors=25)),
        "Нейросеть": scaled(MLPRegressor(hidden_layer_sizes=(32, 16), alpha=1.0,
                                         max_iter=800, random_state=seed)),
    }


def walk_forward(X, y, model, train=1000, test=125, purge=HORIZON):
    """
    Выброс на стыке здесь шире: разметка смотрит на HORIZON дней вперёд,
    значит последние HORIZON строк обучения пересекаются с проверкой.
    """
    rows, n, start = [], len(X), train
    while start + test <= n:
        tr_end = start - purge
        model.fit(X.iloc[:tr_end], y.iloc[:tr_end])
        pred = model.predict(X.iloc[start:start + test])
        rows.append(pd.Series(pred, index=X.index[start:start + test]))
        start += test
    return pd.concat(rows) if rows else pd.Series(dtype=float)


def main() -> int:
    out = lib.ROOT / "charts"
    out.mkdir(parents=True, exist_ok=True)
    style.setup()

    df, _ = lib.load_daily()
    X, y_log, y_raw = targets(df)
    px = lib.aligned(df)[GOLD]
    r = px.pct_change()

    print(f"Золото: {len(X)} дней, предсказываем риск на {HORIZON} дней вперёд\n")

    results, preds = [], {}

    # --- бесплатные ориентиры
    persistence = np.log((r.rolling(21).std() * np.sqrt(lib.TRADING_DAYS)).reindex(X.index))
    ewma = r.ewm(alpha=0.06).std() * np.sqrt(lib.TRADING_DAYS)      # RiskMetrics, λ≈0.94
    ewma = np.log(ewma.reindex(X.index))

    for name, series in (("Упорство: как за месяц", persistence),
                         ("Экспоненциальное сглаживание", ewma)):
        m = series.dropna()
        idx = m.index.intersection(y_log.index)
        results.append({"модель": name,
                        "R²_%": round(100 * r2_score(y_log.loc[idx], m.loc[idx]), 1),
                        "средняя_ошибка": round(mean_absolute_error(
                            np.exp(y_log.loc[idx]), np.exp(m.loc[idx])), 4)})
        preds[name] = m.loc[idx]
        print(f"  {name:30} R² {100*r2_score(y_log.loc[idx], m.loc[idx]):5.1f} %")

    for name, model in zoo().items():
        p = walk_forward(X, y_log, model)
        if p.empty:
            continue
        idx = p.index
        results.append({"модель": name,
                        "R²_%": round(100 * r2_score(y_log.loc[idx], p), 1),
                        "средняя_ошибка": round(mean_absolute_error(
                            np.exp(y_log.loc[idx]), np.exp(p)), 4)})
        preds[name] = p
        print(f"  {name:30} R² {100*r2_score(y_log.loc[idx], p):5.1f} %")

    # ориентиры считались на всей истории, модели — только на проверочной
    # части. Пересчитаем ориентиры на том же куске, иначе сравнение нечестное.
    best_model = max((rr for rr in results if rr["модель"] in zoo()),
                     key=lambda rr: rr["R²_%"])
    common = preds[best_model["модель"]].index
    for name in ("Упорство: как за месяц", "Экспоненциальное сглаживание"):
        idx = preds[name].index.intersection(common)
        row = next(rr for rr in results if rr["модель"] == name)
        row["R²_%"] = round(100 * r2_score(y_log.loc[idx], preds[name].loc[idx]), 1)

    print(f"\nЛучшая модель: {best_model['модель']}, R² {best_model['R²_%']} %")
    base = next(rr for rr in results if rr["модель"] == "Упорство: как за месяц")
    print(f"Упорство на той же части: R² {base['R²_%']} %")

    chart_scores(results, out)
    chart_fit(y_raw, preds[best_model["модель"]], best_model["модель"], out)

    (out / "volatility.json").write_text(
        json.dumps({"горизонт_дней": HORIZON, "результаты": results},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + lib.fmt_table(results))
    return 0


def chart_scores(results: list[dict], out: Path) -> None:
    rows = sorted(results, key=lambda r: r["R²_%"])
    names = [r["модель"] for r in rows]
    vals = [r["R²_%"] for r in rows]
    # ориентиры — серым: это не модели, а планка, которую надо перебить
    base_names = {"Упорство: как за месяц", "Экспоненциальное сглаживание"}
    colors = [style.TEXT_2 if n in base_names else style.S1_BLUE for n in names]

    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    ax.barh(range(len(rows)), vals, color=colors, zorder=3)
    ax.set_yticks(range(len(rows)), names, fontsize=10)
    style.tidy(ax, grid_axis="x")
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.set_title(f"Предсказание риска на {HORIZON} дней вперёд: доля объяснённого разброса")
    ax.set_xlabel("R² на отложенной части")
    for i, v in enumerate(vals):
        ax.annotate(f"{v:.0f}%", xy=(v, i), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=style.TEXT)
    style.caption(fig, "Серым — бесплатные ориентиры. Модель имеет смысл, только если обгоняет их. Сравните с предсказанием знака: там ноль.")
    fig.savefig(out / "14_volatility_scores.png", bbox_inches="tight")
    plt.close(fig)


def chart_fit(actual: pd.Series, pred: pd.Series, name: str, out: Path) -> None:
    idx = pred.index
    a = 100 * actual.loc[idx]
    p = 100 * np.exp(pred)

    fig, ax = plt.subplots(figsize=(11, 4.8))
    ax.plot(a.index, a.values, color=style.TEXT_2, linewidth=1.3, zorder=3)
    ax.plot(p.index, p.values, color=style.S2_ORANGE, linewidth=1.9, zorder=4)
    style.pct_axis(ax)
    style.tidy(ax)
    ax.set_title("Предсказанный риск против случившегося")
    ax.set_ylabel("Годовая волатильность")
    style.label_end(ax, a.index[-1], a.iloc[-1], "как вышло", style.TEXT_2, fontsize=9)
    style.label_end(ax, p.index[-1], p.iloc[-1], "прогноз", style.S2_ORANGE, fontsize=9)
    style.caption(fig, f"Модель: {name}. Прогноз строится только по данным, закрытым на день решения.")
    fig.savefig(out / "15_volatility_fit.png", bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    raise SystemExit(main())
