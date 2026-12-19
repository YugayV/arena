#!/usr/bin/env python3
"""
Сравнение моделей машинного обучения на золоте.

Запуск: python3 research/models.py [--symbol GC=F]

Как здесь устроена честность. Почти любой разбор такого рода выдаёт
красивый результат, который на рынке не повторяется. Причин ровно три, и
каждая закрыта отдельно:

1. ЗАГЛЯДЫВАНИЕ ВПЕРЁД. Признак, посчитанный по сегодняшнему закрытию
   S&P 500, нельзя применять к золоту, которое рассчиталось в 13:30 по
   Нью-Йорку — биржа акций закроется только в 16:00. Поэтому ВСЕ чужие
   рынки сдвинуты ещё на день назад. Это стоит части точности и возвращает
   результату смысл.

2. ПЕРЕМЕШАННАЯ ПРОВЕРКА. Обычная перекрёстная проверка кладёт завтрашний
   день в обучение, а вчерашний в проверку. На временном ряду это
   бессмыслица. Здесь — только движение вперёд: учимся на прошлом,
   проверяемся на следующем куске, между ними выброшен день, чтобы
   разметка обучающего конца не пересекалась с проверочным началом.

3. ПЕРЕБОР. Если прогнать десять моделей и взять лучшую, её результат
   завышен уже потому, что она лучшая из десяти. Поэтому рядом считается
   планка, которую даёт перебор такого размера сам по себе, и приводится
   контрольный прогон на перемешанной разметке: если на ней модель тоже
   «работает», значит, в конвейере течь.

Решение о том, что считать успехом, принято заранее: модель полезна,
только если после вычета спреда площадки она обгоняет и покупку с
удержанием, и правило «всегда в лонге».
"""

from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from sklearn.ensemble import (ExtraTreesClassifier, HistGradientBoostingClassifier,
                              RandomForestClassifier)
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, roc_auc_score
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

import lib
import style
from style import BY_SYMBOL

warnings.filterwarnings("ignore")

GOLD = "GC=F"
SPREAD = 0.30            # спред золота на площадке, в долларах за унцию
SEED = 7


# ------------------------------------------------------------- признаки

def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def build(df: pd.DataFrame, symbol: str = GOLD) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """
    Матрица признаков, разметка и доходность следующего дня.

    Все признаки в строке за день t посчитаны по данным, закрытым к
    вечеру дня t включительно. Разметка — знак изменения дня t+1.
    """
    close = lib.aligned(df, anchor=symbol, field="close")
    high = lib.aligned(df, anchor=symbol, field="high")
    low = lib.aligned(df, anchor=symbol, field="low")

    px = close[symbol]
    r = px.pct_change()
    f = pd.DataFrame(index=px.index)

    # --- собственная история инструмента
    for n in (1, 2, 3, 5, 10, 21, 63):
        f[f"ret_{n}"] = px.pct_change(n)
    for n in (10, 21, 63):
        f[f"vol_{n}"] = r.rolling(n).std()
    f["vol_ratio"] = f["vol_10"] / f["vol_63"]

    tr = pd.concat([high[symbol] - low[symbol],
                    (high[symbol] - px.shift()).abs(),
                    (low[symbol] - px.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    f["atr_rel"] = atr / px

    for n in (20, 50, 200):
        ma = px.rolling(n).mean()
        # расстояние до средней в единицах ATR: так признак сопоставим
        # и при цене 1200, и при 5300
        f[f"dist_ma{n}"] = (px - ma) / atr
    f["above_ma200"] = (px > px.rolling(200).mean()).astype(float)

    f["rsi_14"] = rsi(px, 14)
    hi20, lo20 = px.rolling(20).max(), px.rolling(20).min()
    f["pos_in_range20"] = (px - lo20) / (hi20 - lo20).replace(0, np.nan)

    f["dow"] = px.index.dayofweek
    f["month"] = px.index.month

    # --- чужие рынки, сдвинутые на день (см. причину 1 в шапке файла)
    def cross(name: str, series: pd.Series) -> None:
        s = series.shift(1)
        f[f"{name}_ret1"] = s.pct_change()
        f[f"{name}_ret5"] = s.pct_change(5)
        f[f"{name}_ret21"] = s.pct_change(21)

    for col, name in (("DX-Y.NYB", "dxy"), ("^GSPC", "spx"), ("SI=F", "silver")):
        if col in close.columns:
            cross(name, close[col])

    for col, name in (("^TNX", "tnx"), ("^VIX", "vix")):
        if col in close.columns:
            s = close[col].shift(1)
            f[f"{name}_level"] = s
            f[f"{name}_chg5"] = s.diff(5)
            # уровень сам по себе дрейфует десятилетиями, поэтому даём
            # ещё и положение внутри собственного годового диапазона
            f[f"{name}_z"] = (s - s.rolling(252).mean()) / s.rolling(252).std()

    if "SI=F" in close.columns:
        ratio = (px / close["SI=F"]).shift(1)
        f["gs_ratio_z"] = (ratio - ratio.rolling(252).mean()) / ratio.rolling(252).std()

    fwd = px.pct_change().shift(-1)          # доходность дня t+1
    y = (fwd > 0).astype(int)

    ok = f.replace([np.inf, -np.inf], np.nan).notna().all(axis=1) & fwd.notna()
    return f[ok], y[ok], fwd[ok]


# ---------------------------------------------------------------- модели

def zoo(seed: int = SEED) -> dict:
    """Набор заведомо разных по устройству моделей, а не вариаций одной."""
    def scaled(est):
        return Pipeline([("s", StandardScaler()), ("m", est)])

    return {
        "Логистическая регрессия": scaled(LogisticRegression(C=0.1, max_iter=2000)),
        "Гребневая логистическая": scaled(LogisticRegression(C=0.01, max_iter=2000)),
        "Случайный лес": RandomForestClassifier(
            n_estimators=300, max_depth=5, min_samples_leaf=50,
            random_state=seed, n_jobs=-1),
        "Экстра-деревья": ExtraTreesClassifier(
            n_estimators=300, max_depth=6, min_samples_leaf=50,
            random_state=seed, n_jobs=-1),
        "Градиентный бустинг": HistGradientBoostingClassifier(
            max_depth=3, max_iter=200, learning_rate=0.05,
            min_samples_leaf=50, random_state=seed),
        "Опорные векторы": scaled(SVC(C=1.0, gamma="scale", probability=True,
                                      random_state=seed)),
        "Ближайшие соседи": scaled(KNeighborsClassifier(n_neighbors=50)),
        "Нейросеть": scaled(MLPClassifier(hidden_layer_sizes=(32, 16), alpha=1.0,
                                          max_iter=600, random_state=seed)),
        "Наивный Байес": scaled(GaussianNB()),
    }


def walk_forward(X: pd.DataFrame, y: pd.Series, model,
                 train: int = 1000, test: int = 125, purge: int = 1) -> pd.DataFrame:
    """
    Проверка только вперёд, с выброшенным стыком.

    Разметка строки t смотрит на день t+1, поэтому последняя строка
    обучения пересекается с первым днём проверки. Её выбрасываем — иначе
    модель увидит кусочек того, на чём её проверяют.
    """
    rows = []
    n = len(X)
    start = train
    while start + test <= n:
        tr_end = start - purge
        Xtr, ytr = X.iloc[:tr_end], y.iloc[:tr_end]
        Xte, yte = X.iloc[start:start + test], y.iloc[start:start + test]

        m = model
        m.fit(Xtr, ytr)
        proba = (m.predict_proba(Xte)[:, 1] if hasattr(m, "predict_proba")
                 else m.predict(Xte).astype(float))
        rows.append(pd.DataFrame({"proba": proba, "y": yte.values}, index=Xte.index))
        start += test

    return pd.concat(rows) if rows else pd.DataFrame()


def economics(pred: pd.DataFrame, fwd: pd.Series, px: pd.Series,
              mode: str = "long_short") -> pd.Series:
    """
    Доходность стратегии по сигналам модели, с вычетом спреда.

    Спред площадки — 0,30 доллара за унцию. В долях цены он меняется со
    временем, поэтому считаем его к цене дня, а не к одной константе.
    """
    p = pred["proba"]
    pos = np.sign(p - 0.5) if mode == "long_short" else (p > 0.5).astype(float)
    pos = pd.Series(pos, index=pred.index)

    cost_rate = (SPREAD / px.reindex(pred.index)).ffill()
    turn = pos.diff().abs().fillna(pos.abs())
    return pos * fwd.reindex(pred.index) - turn * cost_rate


def main() -> int:
    ap = argparse.ArgumentParser(description="Сравнение моделей")
    ap.add_argument("--symbol", default=GOLD)
    ap.add_argument("--out", default=str(lib.ROOT / "charts"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    style.setup()
    df, _ = lib.load_daily()
    X, y, fwd = build(df, args.symbol)
    px = lib.aligned(df, anchor=args.symbol)[args.symbol]

    print(f"Инструмент {args.symbol}: {len(X)} дней, признаков {X.shape[1]}, "
          f"{X.index.min().date()} .. {X.index.max().date()}")
    print(f"Доля растущих дней: {100*y.mean():.1f} %\n")

    results, curves = [], {}

    # --- простые ориентиры, без которых цифры моделей ничего не значат
    bh = fwd.copy()
    results.append({**lib.stats(bh, "Купить и держать"), "точность_%": "—",
                    "сбаланс_точн_%": "—", "AUC": "—"})
    curves["Купить и держать"] = bh

    models = zoo()
    for name, m in models.items():
        pred = walk_forward(X, y, m)
        if pred.empty:
            continue
        r = economics(pred, fwd, px)
        acc = accuracy_score(pred["y"], (pred["proba"] > 0.5).astype(int))
        bacc = balanced_accuracy_score(pred["y"], (pred["proba"] > 0.5).astype(int))
        auc = roc_auc_score(pred["y"], pred["proba"])
        results.append({**lib.stats(r, name),
                        "точность_%": round(100 * acc, 1),
                        "сбаланс_точн_%": round(100 * bacc, 1),
                        "AUC": round(auc, 3)})
        curves[name] = r
        print(f"  {name:26} точность {100*acc:5.1f} %  AUC {auc:.3f}  "
              f"Шарп {lib.sharpe(r):+.2f}")

    # --- всегда в лонге, на той же проверочной части
    first = min(c.index.min() for n, c in curves.items() if n != "Купить и держать")
    always = fwd[fwd.index >= first]
    results.append({**lib.stats(always, "Всегда в лонге (та же часть)"),
                    "точность_%": round(100 * y[y.index >= first].mean(), 1),
                    "сбаланс_точн_%": 50.0, "AUC": 0.5})
    curves["Всегда в лонге (та же часть)"] = always

    # --- контроль на течь: перемешанная разметка
    rng = np.random.default_rng(SEED)
    y_shuf = pd.Series(rng.permutation(y.values), index=y.index)
    ctrl = walk_forward(X, y_shuf, zoo()["Градиентный бустинг"])
    ctrl_auc = roc_auc_score(ctrl["y"], ctrl["proba"]) if not ctrl.empty else float("nan")
    print(f"\nКонтроль на перемешанной разметке: AUC {ctrl_auc:.3f} "
          f"(обязано быть около 0.500)")

    # --- планка перебора
    n_trials = len(models)
    n_obs = len(curves["Градиентный бустинг"]) if "Градиентный бустинг" in curves else 1000
    bar = lib.expected_max_sharpe(n_trials, n_obs)
    print(f"Планка перебора: при {n_trials} моделях и {n_obs} днях проверки "
          f"лучший Шарп около {bar:+.2f} получается на чистом шуме. "
          "Результат ниже планки находкой не считается.")

    # ---------------------------------------------------------- графики
    chart_scores(results, out)
    chart_equity(curves, out)
    imp = chart_importance(X, y, out)

    payload = {
        "инструмент": args.symbol,
        "дней": len(X),
        "признаков": int(X.shape[1]),
        "результаты": results,
        "контроль_перемешанная_разметка_AUC": round(float(ctrl_auc), 3),
        "планка_перебора_шарп": round(float(bar), 2),
        "важность_признаков": imp,
    }
    (out / "models.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                     encoding="utf-8")

    print("\n" + lib.fmt_table(results, ["стратегия", "точность_%", "AUC", "Шарп",
                                         "CAGR_%", "просадка_%", "итог_×"]))
    return 0


def chart_scores(results: list[dict], out: Path) -> None:
    rows = [r for r in results if r["AUC"] != "—" and r["стратегия"] != "Всегда в лонге (та же часть)"]
    rows = sorted(rows, key=lambda r: r["AUC"])
    names = [r["стратегия"] for r in rows]
    aucs = [r["AUC"] for r in rows]

    fig, ax = plt.subplots(figsize=(9.5, 5.2))
    colors = [style.POS if a > 0.5 else style.NEG for a in aucs]
    ax.barh(range(len(rows)), [a - 0.5 for a in aucs], left=0.5,
            color=colors, zorder=3)
    ax.axvline(0.5, color=style.TEXT, linewidth=1.4, zorder=4)
    ax.set_yticks(range(len(rows)), names, fontsize=10)
    ax.set_xlim(0.44, 0.56)
    style.tidy(ax, grid_axis="x")
    ax.set_title("Качество предсказания знака следующего дня")
    ax.set_xlabel("AUC: 0,50 — монетка")
    for i, a in enumerate(aucs):
        ax.annotate(f"{a:.3f}", xy=(a, i), xytext=(6 if a > 0.5 else -6, 0),
                    textcoords="offset points", va="center",
                    ha="left" if a > 0.5 else "right", fontsize=9, color=style.TEXT)
    style.caption(fig, "Проверка только вперёд, обучение на прошлом. Столбец отложен от 0,50 — уровня случайного угадывания.")
    fig.savefig(out / "11_model_scores.png", bbox_inches="tight")
    plt.close(fig)


def chart_equity(curves: dict, out: Path) -> None:
    base = "Купить и держать"
    fig, ax = plt.subplots(figsize=(11, 5.4))

    order = sorted([k for k in curves if k != base],
                   key=lambda k: -float((1 + curves[k]).cumprod().iloc[-1]))
    show = order[:3] + [base]

    for i, name in enumerate(show):
        s = curves[name]
        eq = (1 + s).cumprod()
        col = BY_SYMBOL["GC=F"] if name == base else style.SERIES[i % len(style.SERIES)]
        lw = 2.4 if name == base else 1.8
        ax.plot(eq.index, eq.values, color=col, linewidth=lw, zorder=3)
        style.label_end(ax, eq.index[-1], eq.iloc[-1],
                        f"{name} ×{eq.iloc[-1]:.2f}", col, fontsize=9)

    for name in order[3:]:
        eq = (1 + curves[name]).cumprod()
        ax.plot(eq.index, eq.values, color="#d9d9d9", linewidth=1.0, zorder=2)

    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"×{v:.1f}"))
    ax.yaxis.set_minor_formatter(plt.NullFormatter())
    style.tidy(ax)
    ax.set_title("Счёт стратегий на проверочной части, после вычета спреда")
    ax.set_ylabel("Рост вложенного, лог. шкала")
    style.caption(fig, "Серым — остальные модели. Спред 0,30 доллара за унцию списывается при каждой смене позиции.")
    fig.savefig(out / "12_model_equity.png", bbox_inches="tight")
    plt.close(fig)


def chart_importance(X: pd.DataFrame, y: pd.Series, out: Path) -> list:
    """Важность по перестановке — на отложенной части, а не на обучении."""
    from sklearn.inspection import permutation_importance

    split = int(len(X) * 0.75)
    m = zoo()["Градиентный бустинг"]
    m.fit(X.iloc[:split], y.iloc[:split])
    pi = permutation_importance(m, X.iloc[split:], y.iloc[split:],
                                n_repeats=12, random_state=SEED, scoring="roc_auc")

    imp = sorted(zip(X.columns, pi.importances_mean, pi.importances_std),
                 key=lambda t: t[1], reverse=True)[:14]
    imp = imp[::-1]

    fig, ax = plt.subplots(figsize=(9.5, 5.6))
    names = [t[0] for t in imp]
    vals = [t[1] for t in imp]
    errs = [t[2] for t in imp]
    ax.barh(range(len(imp)), vals, xerr=errs, color=style.S1_BLUE, zorder=3,
            error_kw={"ecolor": "#b0b0b0", "elinewidth": 1})
    ax.axvline(0, color=style.TEXT, linewidth=1.2, zorder=4)
    ax.set_yticks(range(len(imp)), names, fontsize=9)
    style.tidy(ax, grid_axis="x")
    ax.set_title("Какие признаки реально работают")
    ax.set_xlabel("Падение AUC при перемешивании признака")
    style.caption(fig, "Усы — разброс по 12 перестановкам. Признак слева от нуля модели мешает.")
    fig.savefig(out / "13_feature_importance.png", bbox_inches="tight")
    plt.close(fig)

    return [{"признак": n, "вклад": round(float(v), 4)} for n, v in zip(names[::-1], vals[::-1])]


if __name__ == "__main__":
    raise SystemExit(main())
