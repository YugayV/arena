#!/usr/bin/env python3
"""
Разные стратегии на разных рынках.

Запуск: python3 research/strategies.py

Шесть правил, по устройству непохожих друг на друга, проверяются на пяти
рынках с разным характером. Смысл не в том, чтобы найти лучшую строку в
таблице — лучшая строка найдётся всегда. Смысл в том, чтобы увидеть,
какие правила работают НА РАЗНЫХ рынках, а какие только на одном. Первое
— свойство рынков, второе — совпадение.

Издержки берутся из справочника площадки (arena/instruments.py), то есть
те же, по которым считается турнир. Списываются при каждой смене позиции.

Отдельно проверяется вывод из разбора моделей: направление предсказать
нельзя, а риск можно. Стратегия «Тренд с нормировкой на риск» не
угадывает направление — она берёт обычный трендовый сигнал и делит
объём на предсказанную волатильность.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

import lib
import style
from style import BY_SYMBOL, RU_NAME

# спред из справочника площадки, в цене инструмента
SPREAD = {
    "GC=F": 0.30,
    "SI=F": 0.025,
    "EURUSD=X": 0.00008,
    "^GSPC": 0.50,
    "BTC-USD": 20.0,
}
MARKETS = list(SPREAD)
TARGET_VOL = 0.15          # 15 % годовых — ориентир для нормировки объёма


# ------------------------------------------------------------- стратегии
# Каждая возвращает ряд позиций: +1 лонг, -1 шорт, 0 вне рынка.
# Позиция на день t принимается по данным, закрытым на день t, и
# работает в доходности дня t+1. Сдвиг делается один раз в run().

def buy_hold(px: pd.Series, **_) -> pd.Series:
    return pd.Series(1.0, index=px.index)


def ma_cross(px: pd.Series, fast: int = 50, slow: int = 200, **_) -> pd.Series:
    f, s = px.rolling(fast).mean(), px.rolling(slow).mean()
    return np.sign(f - s).fillna(0)


def momentum(px: pd.Series, look: int = 252, skip: int = 21, **_) -> pd.Series:
    """Моментум 12-1: последний месяц пропускается — он склонен к развороту."""
    return np.sign(px.shift(skip) / px.shift(look) - 1).fillna(0)


def donchian(px: pd.Series, enter: int = 55, exit_: int = 20, **_) -> pd.Series:
    """Пробой канала: вход по новому экстремуму, выход по обратному."""
    hi = px.rolling(enter).max()
    lo = px.rolling(enter).min()
    hi_x = px.rolling(exit_).max()
    lo_x = px.rolling(exit_).min()

    pos = pd.Series(np.nan, index=px.index)
    pos[px >= hi] = 1.0
    pos[px <= lo] = -1.0
    # выход в ноль, когда цена вернулась за короткий канал
    pos[(px <= lo_x) & (pos.ffill() == 1)] = 0.0
    pos[(px >= hi_x) & (pos.ffill() == -1)] = 0.0
    return pos.ffill().fillna(0)


def rsi2(px: pd.Series, **_) -> pd.Series:
    """
    Возврат к среднему: покупка перепроданности, но только выше 200-дневной.

    Без фильтра тренда это правило ловит падающий нож — что и видно,
    когда его прогоняют по медвежьему рынку без фильтра.
    """
    d = px.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 2, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 2, adjust=False).mean()
    r = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    trend_ok = px > px.rolling(200).mean()

    pos = pd.Series(np.nan, index=px.index)
    pos[(r < 10) & trend_ok] = 1.0
    pos[r > 70] = 0.0
    return pos.ffill().fillna(0)


def trend_vol_scaled(px: pd.Series, vol_hat: pd.Series | None = None, **_) -> pd.Series:
    """
    Тренд, нормированный на предсказанный риск.

    Направление берётся простое — выше или ниже 200-дневной. Весь смысл
    в объёме: он обратно пропорционален ожидаемой волатильности, чтобы
    риск в деньгах оставался одинаковым и в тихом рынке, и в шторме.
    Ограничение сверху нужно, чтобы в сверхтихий период плечо не ушло в
    небо на одном делении малого числа.
    """
    direction = np.sign(px - px.rolling(200).mean()).fillna(0)
    if vol_hat is None:
        vol_hat = px.pct_change().ewm(alpha=0.06).std() * np.sqrt(lib.TRADING_DAYS)
    size = (TARGET_VOL / vol_hat.replace(0, np.nan)).clip(upper=3.0)
    return (direction * size).fillna(0)


STRATEGIES = {
    "Купить и держать": buy_hold,
    "Пересечение средних 50/200": ma_cross,
    "Моментум 12-1": momentum,
    "Пробой канала 55/20": donchian,
    "Возврат к среднему RSI(2)": rsi2,
    "Тренд с нормировкой на риск": trend_vol_scaled,
}


def run(px: pd.Series, fn, spread: float, **kw) -> tuple[pd.Series, pd.Series]:
    """Доходность стратегии с вычетом издержек, и сама позиция."""
    pos = fn(px, **kw)
    fwd = px.pct_change().shift(-1)              # доходность следующего дня
    cost = (spread / px).fillna(0)
    turn = pos.diff().abs().fillna(pos.abs())
    return (pos * fwd - turn * cost).dropna(), pos


# Периоды выбраны по форме рынка золота, а не по календарю: границы взяты
# из графика истории — спад, затишье, подъём и слом 2026 года.
PERIODS = {
    "2012–2015, спад": ("2012-01-01", "2015-12-31"),
    "2016–2018, затишье": ("2016-01-01", "2018-12-31"),
    "2019–2025, подъём": ("2019-01-01", "2025-12-31"),
    "2026, слом": ("2026-01-01", "2026-12-31"),
}


def main() -> int:
    out = lib.ROOT / "charts"
    out.mkdir(parents=True, exist_ok=True)
    style.setup()

    df, _ = lib.load_daily()
    table, curves, grid = [], {}, {}

    for sym in MARKETS:
        px = lib.aligned(df, anchor=sym)[sym].dropna()
        if len(px) < 600:
            continue
        for name, fn in STRATEGIES.items():
            r, pos = run(px, fn, SPREAD[sym])
            st = lib.stats(r, name, position=pos)
            st["рынок"] = RU_NAME.get(sym, sym)
            table.append(st)
            grid[(RU_NAME.get(sym, sym), name)] = st["Шарп"]
            if sym == "GC=F":
                curves[name] = r

    # ------- сколько правил держится на РАЗНЫХ рынках, а не на одном
    per_strategy = {}
    for name in STRATEGIES:
        vals = [grid[(RU_NAME.get(s, s), name)] for s in MARKETS
                if (RU_NAME.get(s, s), name) in grid]
        per_strategy[name] = {
            "медианный_Шарп": round(float(np.median(vals)), 2),
            "рынков_в_плюсе": int(sum(v > 0 for v in vals)),
            "рынков_всего": len(vals),
        }

    n_obs = int(np.median([len(run(lib.aligned(df, anchor=s)[s].dropna(),
                                   STRATEGIES["Моментум 12-1"], SPREAD[s])[0])
                           for s in MARKETS]))
    bar = lib.expected_max_sharpe(len(STRATEGIES) * len(MARKETS), n_obs)

    print(f"Проверено {len(STRATEGIES)} правил на {len(MARKETS)} рынках.")
    print(f"Планка перебора: при {len(STRATEGIES)*len(MARKETS)} сочетаниях и {n_obs} "
          f"днях лучший Шарп около {bar:+.2f} получается на чистом шуме.\n")

    for name, v in sorted(per_strategy.items(), key=lambda t: -t[1]["медианный_Шарп"]):
        mark = "держится" if v["рынков_в_плюсе"] >= 4 else "только местами"
        print(f"  {name:30} медианный Шарп {v['медианный_Шарп']:+.2f}  "
              f"в плюсе на {v['рынков_в_плюсе']}/{v['рынков_всего']} рынках — {mark}")

    # ------- та же шестёрка по периодам: средняя за 15 лет прячет режимы
    gold = lib.aligned(df, anchor="GC=F")["GC=F"].dropna()
    by_period = {}
    for pname, (a, b) in PERIODS.items():
        for name, fn in STRATEGIES.items():
            r, pos = run(gold, fn, SPREAD["GC=F"])
            seg = r[(r.index >= a) & (r.index <= b)]
            if len(seg) < 40:
                continue
            by_period[(pname, name)] = {
                "CAGR_%": round(100 * lib.cagr((1 + seg).cumprod()), 1),
                "Шарп": round(lib.sharpe(seg), 2),
                "просадка_%": round(100 * lib.max_drawdown((1 + seg).cumprod()), 1),
            }

    print("\nЗолото по периодам, доходность в годовом выражении:")
    rows = []
    for name in STRATEGIES:
        row = {"правило": name}
        for pname in PERIODS:
            v = by_period.get((pname, name))
            row[pname] = f"{v['CAGR_%']:+.0f} %" if v else "—"
        rows.append(row)
    print(lib.fmt_table(rows))

    chart_grid(grid, out)
    chart_gold_equity(curves, out)
    chart_dd(curves, out)
    chart_periods(by_period, out)

    (out / "strategies.json").write_text(json.dumps(
        {"таблица": table, "по_стратегиям": per_strategy,
         "планка_перебора": round(float(bar), 2),
         "по_периодам": {f"{p} | {s}": v for (p, s), v in by_period.items()}},
        ensure_ascii=False, indent=2), encoding="utf-8")

    gold_rows = [t for t in table if t["рынок"] == RU_NAME["GC=F"]]
    print("\nЗолото подробно:")
    print(lib.fmt_table(gold_rows, ["стратегия", "CAGR_%", "Шарп", "просадка_%",
                                    "доля_прибыльных_%", "итог_×"]))
    return 0


def chart_periods(by_period: dict, out: Path) -> None:
    """Те же правила по режимам: средняя за 15 лет прячет самое важное."""
    names = list(STRATEGIES)
    periods = list(PERIODS)
    m = np.array([[by_period.get((p, n), {}).get("CAGR_%", np.nan) for p in periods]
                  for n in names])

    fig, ax = plt.subplots(figsize=(9.6, 5.0))
    lim = np.nanmax(np.abs(m))
    im = ax.imshow(m, cmap="RdBu_r", vmin=-lim, vmax=lim, aspect="auto")
    ax.set_xticks(range(len(periods)), periods, rotation=12, ha="right")
    ax.set_yticks(range(len(names)), names)
    for i in range(len(names)):
        for j in range(len(periods)):
            v = m[i, j]
            if not np.isnan(v):
                ax.text(j, i, f"{v:+.0f}%", ha="center", va="center", fontsize=9,
                        color="#ffffff" if abs(v) > lim * 0.55 else style.TEXT)
    ax.set_title("Золото: доходность правил по режимам рынка, годовых")
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, shrink=0.85)
    cb.outline.set_visible(False)
    cb.set_label("Годовая доходность", color=style.TEXT_2)
    fig.subplots_adjust(bottom=0.24)
    style.caption(fig, "Последний столбец — текущий режим. Правило, зелёное во всех четырёх, встречается редко.")
    fig.savefig(out / "19_periods.png", bbox_inches="tight")
    plt.close(fig)


def chart_grid(grid: dict, out: Path) -> None:
    markets = [RU_NAME.get(s, s) for s in MARKETS]
    names = list(STRATEGIES)
    m = np.array([[grid.get((mk, nm), np.nan) for mk in markets] for nm in names])

    fig, ax = plt.subplots(figsize=(9.2, 5.0))
    lim = np.nanmax(np.abs(m))
    im = ax.imshow(m, cmap="RdBu_r", vmin=-lim, vmax=lim, aspect="auto")
    ax.set_xticks(range(len(markets)), markets, rotation=20, ha="right")
    ax.set_yticks(range(len(names)), names)
    for i in range(len(names)):
        for j in range(len(markets)):
            v = m[i, j]
            if not np.isnan(v):
                ax.text(j, i, f"{v:+.2f}", ha="center", va="center", fontsize=9,
                        color="#ffffff" if abs(v) > lim * 0.55 else style.TEXT)
    ax.set_title("Коэффициент Шарпа: правило × рынок")
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, shrink=0.85)
    cb.outline.set_visible(False)
    cb.set_label("Шарп", color=style.TEXT_2)
    fig.subplots_adjust(bottom=0.26)
    style.caption(fig, "Правило имеет смысл, если держится на нескольких рынках. Одна яркая клетка — обычно совпадение.")
    fig.savefig(out / "16_strategy_grid.png", bbox_inches="tight")
    plt.close(fig)


def chart_gold_equity(curves: dict, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(11, 5.4))
    for i, (name, r) in enumerate(sorted(
            curves.items(), key=lambda t: -float((1 + t[1]).cumprod().iloc[-1]))):
        eq = (1 + r).cumprod()
        col = BY_SYMBOL["GC=F"] if name == "Купить и держать" else style.SERIES[i % 7]
        ax.plot(eq.index, eq.values, color=col, linewidth=2.0, zorder=3)
        style.label_end(ax, eq.index[-1], eq.iloc[-1], f"×{eq.iloc[-1]:.1f}  {name}",
                        col, fontsize=9)
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"×{v:.1f}"))
    ax.yaxis.set_minor_formatter(plt.NullFormatter())
    style.tidy(ax)
    ax.set_title("Золото: шесть правил на одной истории, после издержек")
    ax.set_ylabel("Рост вложенного, лог. шкала")
    style.caption(fig, "Спред 0,30 доллара за унцию списывается при каждой смене позиции. 2012–2026.")
    fig.savefig(out / "17_gold_strategies.png", bbox_inches="tight")
    plt.close(fig)


def chart_dd(curves: dict, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(11, 4.6))
    for i, (name, r) in enumerate(curves.items()):
        eq = (1 + r).cumprod()
        dd = 100 * (eq / eq.cummax() - 1)
        col = BY_SYMBOL["GC=F"] if name == "Купить и держать" else style.SERIES[i % 7]
        lw = 2.2 if name in ("Купить и держать", "Тренд с нормировкой на риск") else 1.1
        a = 1.0 if lw > 2 else 0.45
        ax.plot(dd.index, dd.values, color=col, linewidth=lw, alpha=a, zorder=3)
    style.pct_axis(ax)
    style.tidy(ax)
    ax.set_title("Просадки тех же правил: главное отличие не в доходности")
    ax.set_ylabel("Просадка от пика")

    for name in ("Купить и держать", "Тренд с нормировкой на риск"):
        if name in curves:
            eq = (1 + curves[name]).cumprod()
            dd = 100 * (eq / eq.cummax() - 1)
            col = BY_SYMBOL["GC=F"] if name == "Купить и держать" else style.SERIES[5]
            style.label_end(ax, dd.index[-1], dd.iloc[-1], name, col, fontsize=9)
    style.caption(fig, "Остальные правила — тонкими линиями. Выделены покупка с удержанием и нормировка на риск.")
    fig.savefig(out / "18_drawdowns.png", bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    raise SystemExit(main())
