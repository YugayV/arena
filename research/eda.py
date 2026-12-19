#!/usr/bin/env python3
"""
Предварительный разбор: что вообще представляют собой эти ряды.

Запуск: python3 research/eda.py [--out research/charts]

Смысл шага — до всякой модели понять, с чем имеем дело: какой у золота
режим сейчас, насколько тяжелы хвосты, есть ли в ряду память, с чем
золото связано и насколько эта связь устойчива. Без этого выбор модели
становится угадыванием, а любой результат — случайностью.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

import lib
import style
from style import BY_SYMBOL, RU_NAME

GOLD = "GC=F"
SRC = "Источник: Yahoo Finance, дневные свечи. Золото и серебро с 2012 года: ранее в ряду до 35 % невозможных свечей."

findings: list[str] = []
numbers: dict = {}


def note(text: str) -> None:
    findings.append(text)
    print("  ·", text)


# ------------------------------------------------------------- 1. история

def chart_history(p: pd.DataFrame, out: Path) -> None:
    g = p[GOLD].dropna()
    ma200 = g.rolling(200).mean()
    dd = 100 * (g / g.cummax() - 1)

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(11, 7.2), sharex=True,
        gridspec_kw={"height_ratios": [2.4, 1], "hspace": 0.12})

    ax1.plot(g.index, g.values, color=BY_SYMBOL[GOLD], zorder=3)
    ax1.plot(ma200.index, ma200.values, color=style.TEXT_2, linewidth=1.4,
             linestyle="--", zorder=2)
    ax1.set_yscale("log")
    ax1.set_yticks([1200, 1600, 2000, 2600, 3400, 4400, 5600])
    # Логарифмическая шкала сама подписывает промежуточные деления в виде
    # 4 × 10³ — рядом с нашими подписями это мусор.
    ax1.yaxis.set_minor_formatter(plt.NullFormatter())
    style.money_axis(ax1)
    style.tidy(ax1)
    ax1.set_title("Золото: вся проверенная история и текущая просадка")
    ax1.set_ylabel("Доллары за унцию, лог. шкала")

    peak_i = g.idxmax()
    ax1.scatter([peak_i], [g.loc[peak_i]], s=36, color=style.NEG, zorder=5)
    ax1.annotate(f"пик {g.loc[peak_i]:,.0f}".replace(",", " ") + f"\n{peak_i.date()}",
                 xy=(peak_i, g.loc[peak_i]), xytext=(-70, -4),
                 textcoords="offset points", fontsize=9, color=style.NEG,
                 fontweight="bold", ha="right")
    style.label_end(ax1, g.index[-1], g.iloc[-1], f"{g.iloc[-1]:,.0f}".replace(",", " "),
                    BY_SYMBOL[GOLD])
    style.label_end(ax1, ma200.index[-1], ma200.iloc[-1], "200 дней", style.TEXT_2,
                    fontsize=9, weight="400")

    ax2.fill_between(dd.index, dd.values, 0, color=style.NEG, alpha=0.18, zorder=2)
    ax2.plot(dd.index, dd.values, color=style.NEG, linewidth=1.2, zorder=3)
    style.pct_axis(ax2)
    style.tidy(ax2)
    ax2.set_ylabel("Просадка от пика")
    style.label_end(ax2, dd.index[-1], dd.iloc[-1], f"{dd.iloc[-1]:.0f}%", style.NEG)

    style.caption(fig, SRC)
    fig.savefig(out / "01_gold_history.png", bbox_inches="tight")
    plt.close(fig)

    numbers["цена"] = round(float(g.iloc[-1]), 1)
    numbers["пик"] = round(float(g.max()), 1)
    numbers["дата_пика"] = str(peak_i.date())
    numbers["просадка_сейчас_%"] = round(float(dd.iloc[-1]), 1)
    note(f"Золото {g.iloc[-1]:,.0f} — это {dd.iloc[-1]:.0f} % от пика {g.max():,.0f} "
         f"({peak_i.date()}). Цена ниже 200-дневной средней, режим сменился.")


# --------------------------------------------------- 2. распределение

def chart_returns(p: pd.DataFrame, out: Path) -> None:
    r = p[GOLD].pct_change().dropna() * 100

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.4))
    fig.subplots_adjust(wspace=0.25)

    ax1.hist(r, bins=90, color=BY_SYMBOL[GOLD], alpha=0.85, zorder=3)
    xs = np.linspace(r.min(), r.max(), 400)
    norm = (1 / (r.std() * np.sqrt(2 * np.pi))) * np.exp(-0.5 * ((xs - r.mean()) / r.std()) ** 2)
    ax1.plot(xs, norm * len(r) * (r.max() - r.min()) / 90, color=style.TEXT_2,
             linewidth=1.6, linestyle="--", zorder=4)
    style.tidy(ax1)
    ax1.set_title("Дневные изменения против нормального закона")
    ax1.set_xlabel("Изменение за день, %")
    ax1.set_ylabel("Дней")
    ax1.annotate("нормальное\nраспределение", xy=(r.std() * 1.5, norm.max() * len(r) *
                 (r.max() - r.min()) / 90 * 0.55), fontsize=9, color=style.TEXT_2)

    from scipy import stats as sps
    sps.probplot(r, dist="norm", plot=None)
    osm, osr = sps.probplot(r, dist="norm", fit=False)
    ax2.scatter(osm, osr, s=7, color=BY_SYMBOL[GOLD], alpha=0.6, zorder=3)
    lim = max(abs(osm).max(), abs(osr).max())
    ax2.plot([-lim, lim], [-lim, lim], color=style.TEXT_2, linewidth=1.4,
             linestyle="--", zorder=4)
    style.tidy(ax2, grid_axis="both")
    ax2.set_title("Квантили: хвосты тяжелее нормальных")
    ax2.set_xlabel("Теоретические квантили")
    ax2.set_ylabel("Наблюдённые, %")

    style.caption(fig, SRC)
    fig.savefig(out / "02_returns_distribution.png", bbox_inches="tight")
    plt.close(fig)

    kurt = float(sps.kurtosis(r, fisher=True))
    skew = float(sps.skew(r))
    jb_p = float(sps.jarque_bera(r).pvalue)
    sigma3 = int((r.abs() > 3 * r.std()).sum())
    expected3 = 0.0027 * len(r)
    numbers.update({"эксцесс": round(kurt, 2), "асимметрия": round(skew, 2),
                    "дней_свыше_3σ": sigma3, "ожидалось_3σ": round(expected3, 1)})
    note(f"Хвосты тяжёлые: эксцесс {kurt:.1f} против 0 у нормального, "
         f"движений больше 3σ — {sigma3} при ожидаемых {expected3:.0f}. "
         f"Нормальность отвергается (p = {jb_p:.1e}).")
    note(f"Асимметрия {skew:+.2f}: " + ("резкие падения глубже резких ростов."
         if skew < 0 else "резкие росты сильнее резких падений — редкость для сырья."))


# ------------------------------------------------------- 3. волатильность

def chart_volatility(p: pd.DataFrame, out: Path) -> None:
    r = p[GOLD].pct_change()
    vol = r.rolling(21).std() * np.sqrt(lib.TRADING_DAYS) * 100
    vol_long = r.rolling(252).std() * np.sqrt(lib.TRADING_DAYS) * 100

    fig, ax = plt.subplots(figsize=(11, 4.6))
    ax.plot(vol.index, vol.values, color=BY_SYMBOL[GOLD], linewidth=1.4, zorder=3)
    ax.plot(vol_long.index, vol_long.values, color=style.TEXT_2, linewidth=1.8,
            zorder=4)
    style.pct_axis(ax)
    style.tidy(ax)
    ax.set_title("Волатильность золота в годовом выражении")
    ax.set_ylabel("Годовая волатильность")
    style.label_end(ax, vol.index[-1], vol.iloc[-1], f"21 день: {vol.iloc[-1]:.0f}%",
                    BY_SYMBOL[GOLD], fontsize=9)
    style.label_end(ax, vol_long.index[-1], vol_long.iloc[-1],
                    f"год: {vol_long.iloc[-1]:.0f}%", style.TEXT_2, fontsize=9)

    med = float(vol.median())
    ax.axhline(med, color=MID_LINE, linewidth=1.0, linestyle=":", zorder=2)
    ax.annotate(f"медиана за всю историю {med:.0f}%", xy=(vol.index[int(len(vol) * 0.05)], med),
                xytext=(0, 6), textcoords="offset points", fontsize=9, color=style.TEXT_2)

    style.caption(fig, SRC)
    fig.savefig(out / "03_volatility.png", bbox_inches="tight")
    plt.close(fig)

    numbers.update({"волатильность_21д_%": round(float(vol.iloc[-1]), 1),
                    "волатильность_медиана_%": round(med, 1)})
    rel = vol.iloc[-1] / med
    note(f"Текущая волатильность {vol.iloc[-1]:.0f} % против медианных {med:.0f} % — "
         f"в {rel:.1f} раза выше нормы. Размер позиции по фиксированному проценту "
         f"риска обязан это учитывать, иначе риск на сделку вырастет во столько же раз.")


MID_LINE = "#c9c9c9"


# -------------------------------------------------------- 4. связи рынков

def chart_correlations(p: pd.DataFrame, out: Path) -> None:
    rets = p.pct_change()
    win = 126
    pairs = ["DX-Y.NYB", "^TNX", "^GSPC"]

    fig, ax = plt.subplots(figsize=(11, 4.8))
    for sym in pairs:
        c = rets[GOLD].rolling(win).corr(rets[sym]).dropna()
        ax.plot(c.index, c.values, color=BY_SYMBOL[sym], linewidth=1.8, zorder=3)
        style.label_end(ax, c.index[-1], c.iloc[-1], RU_NAME[sym], BY_SYMBOL[sym],
                        fontsize=9)
        numbers[f"корр_{sym}"] = round(float(c.iloc[-1]), 2)

    ax.axhline(0, color=style.TEXT_2, linewidth=1.0, zorder=2)
    style.tidy(ax)
    ax.set_ylim(-1, 1)
    ax.set_title("Связь золота с другими рынками, скользящее окно полгода")
    ax.set_ylabel("Корреляция дневных изменений")
    style.caption(fig, SRC + "  Ноль — отсутствие связи; ниже нуля золото и рынок расходятся.")
    fig.savefig(out / "04_correlations.png", bbox_inches="tight")
    plt.close(fig)

    cd = rets[GOLD].rolling(win).corr(rets["DX-Y.NYB"]).dropna()
    cs = rets[GOLD].rolling(win).corr(rets["^GSPC"]).dropna()
    share_pos = 100 * float((cd > 0).mean())
    note(f"Обратная связь с долларом держится: сейчас {cd.iloc[-1]:+.2f} при средней "
         f"{cd.mean():+.2f} за весь период, положительной она была лишь "
         f"{share_pos:.0f} % времени. Это самая устойчивая зависимость золота, "
         "и единственная, на которую можно опираться в признаках.")
    note(f"А вот связь с акциями неустойчива: сейчас {cs.iloc[-1]:+.2f}, "
         f"а размах по истории от {cs.min():+.2f} до {cs.max():+.2f}. "
         "Золото то защитный актив, то обычный рисковый — признак из S&P 500 "
         "будет менять знак прямо во время работы модели.")


def chart_corr_matrix(p: pd.DataFrame, out: Path) -> None:
    rets = p.pct_change().dropna()
    cols = [GOLD, "SI=F", "DX-Y.NYB", "^TNX", "^GSPC", "^VIX", "EURUSD=X", "BTC-USD"]
    cols = [c for c in cols if c in rets.columns]
    m = rets[cols].corr()

    fig, ax = plt.subplots(figsize=(7.6, 6.4))
    # полярная величина: два полюса и нейтральная середина, без радуги
    im = ax.imshow(m.values, cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(cols)), [RU_NAME[c] for c in cols], rotation=38, ha="right")
    ax.set_yticks(range(len(cols)), [RU_NAME[c] for c in cols])
    for i in range(len(cols)):
        for j in range(len(cols)):
            v = m.values[i, j]
            ax.text(j, i, f"{v:+.2f}", ha="center", va="center", fontsize=9,
                    color="#ffffff" if abs(v) > 0.55 else style.TEXT)
    ax.set_title("Корреляции дневных изменений, весь период")
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, shrink=0.8)
    cb.outline.set_visible(False)
    cb.set_label("Корреляция", color=style.TEXT_2)
    fig.subplots_adjust(bottom=0.26)
    style.caption(fig, SRC)
    fig.savefig(out / "05_corr_matrix.png", bbox_inches="tight")
    plt.close(fig)


# -------------------------------------------------------- 5. сезонность

def chart_seasonality(p: pd.DataFrame, out: Path) -> None:
    r = p[GOLD].pct_change().dropna()
    by_month = r.groupby(r.index.month).agg(["mean", "count", "std"])
    by_dow = r.groupby(r.index.dayofweek).agg(["mean", "count", "std"])

    months = ["янв", "фев", "мар", "апр", "май", "июн",
              "июл", "авг", "сен", "окт", "ноя", "дек"]
    dows = ["пн", "вт", "ср", "чт", "пт"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.3),
                                   gridspec_kw={"width_ratios": [2, 1]})
    fig.subplots_adjust(wspace=0.22)

    mm = by_month["mean"] * 21 * 100          # в процентах за месяц
    ax1.bar(range(1, 13), mm.values,
            color=[style.POS if v > 0 else style.NEG for v in mm.values], zorder=3)
    ax1.axhline(0, color=style.TEXT_2, linewidth=1.0, zorder=4)
    ax1.set_xticks(range(1, 13), months)
    style.pct_axis(ax1, 1)
    style.tidy(ax1)
    ax1.set_title("Средний месяц золота за 15 лет")
    ax1.set_ylabel("Доходность за месяц")

    dd = by_dow["mean"][:5] * 100
    ax2.bar(range(5), dd.values,
            color=[style.POS if v > 0 else style.NEG for v in dd.values], zorder=3)
    ax2.axhline(0, color=style.TEXT_2, linewidth=1.0, zorder=4)
    ax2.set_xticks(range(5), dows)
    style.pct_axis(ax2, 2)
    style.tidy(ax2)
    ax2.set_title("Средний день недели")

    style.caption(fig, SRC + "  Полосы — средние по 15 наблюдениям на месяц: шум сопоставим с величиной.")
    fig.savefig(out / "06_seasonality.png", bbox_inches="tight")
    plt.close(fig)

    # проверка значимости: без неё сезонность — узор в шуме
    from scipy import stats as sps
    best = int(mm.idxmax())
    worst = int(mm.idxmin())
    t_best = sps.ttest_1samp(r[r.index.month == best], 0)
    # Месяцев двенадцать, и лучший выбран уже ПОСЛЕ того, как мы увидели
    # все. Сравнивать его p с 0,05 нельзя: порог надо делить на число
    # просмотренных вариантов, иначе «находкой» станет лучший из шума.
    thr = 0.05 / 12
    ok = bool(t_best.pvalue < thr)
    note(f"Сезонность: лучший месяц — {months[best-1]} ({mm.max():+.1f} %), худший — "
         f"{months[worst-1]} ({mm.min():+.1f} %). У лучшего p = {t_best.pvalue:.3f} "
         f"при пороге {thr:.4f} (поправка на 12 просмотренных месяцев) — "
         + ("связь выдерживает поправку." if ok else
            "это лучший из двенадцати вариантов, то есть ожидаемый результат перебора, "
            "а не свойство рынка."))
    numbers["сезонность_значима_с_поправкой"] = ok
    numbers["сезонность_p"] = round(float(t_best.pvalue), 4)


# ------------------------------------------------------------- 6. память

def chart_autocorr(p: pd.DataFrame, out: Path) -> None:
    r = p[GOLD].pct_change().dropna()
    lags = range(1, 26)
    ac = [r.autocorr(lag=k) for k in lags]
    ac_abs = [r.abs().autocorr(lag=k) for k in lags]
    ci = 1.96 / np.sqrt(len(r))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.2), sharey=True)
    fig.subplots_adjust(wspace=0.08)

    for ax, vals, title in ((ax1, ac, "Сами изменения: памяти нет"),
                            (ax2, ac_abs, "Их размах: память сильная")):
        ax.bar(list(lags), vals, color=BY_SYMBOL[GOLD], zorder=3, width=0.65)
        ax.axhspan(-ci, ci, color=MID_LINE, alpha=0.5, zorder=2)
        ax.axhline(0, color=style.TEXT_2, linewidth=1.0, zorder=4)
        style.tidy(ax)
        ax.set_title(title)
        ax.set_xlabel("Сдвиг, дней")
    ax1.set_ylabel("Автокорреляция")
    ax1.annotate("полоса случайности", xy=(14, ci), xytext=(0, 8),
                 textcoords="offset points", fontsize=9, color=style.TEXT_2)

    style.caption(fig, SRC + "  Серая полоса — границы, внутри которых значение неотличимо от нуля.")
    fig.savefig(out / "07_autocorrelation.png", bbox_inches="tight")
    plt.close(fig)

    sig = sum(1 for v in ac if abs(v) > ci)
    note(f"Направление дня почти непредсказуемо: из 25 сдвигов значимы {sig}. "
         f"Зато размах имеет память — автокорреляция |изменений| на первом сдвиге "
         f"{ac_abs[0]:.2f}. Отсюда вывод: предсказывать стоит риск, а не знак.")
    numbers["автокорр_знак_значимых"] = sig
    numbers["автокорр_размах_1"] = round(float(ac_abs[0]), 2)


# ------------------------------------------------------------ 7. режимы

def chart_regimes(p: pd.DataFrame, out: Path) -> None:
    g = p[GOLD].dropna()
    r = g.pct_change()
    above = g > g.rolling(200).mean()
    vol = r.rolling(21).std()
    high_vol = vol > vol.rolling(252).median()

    groups = {
        "Выше 200 дней,\nспокойно": r[above & ~high_vol],
        "Выше 200 дней,\nштормит": r[above & high_vol],
        "Ниже 200 дней,\nспокойно": r[~above & ~high_vol],
        "Ниже 200 дней,\nштормит": r[~above & high_vol],
    }

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.5),
                                   gridspec_kw={"width_ratios": [1.3, 1]})
    fig.subplots_adjust(wspace=0.26)

    names = list(groups)
    means = [100 * lib.TRADING_DAYS * groups[n].mean() for n in names]
    ax1.barh(range(4), means,
             color=[style.POS if v > 0 else style.NEG for v in means], zorder=3)
    ax1.set_yticks(range(4), names, fontsize=9)
    ax1.invert_yaxis()
    ax1.axvline(0, color=style.TEXT_2, linewidth=1.0, zorder=4)
    ax1.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    style.tidy(ax1, grid_axis="x")
    ax1.set_title("Доходность в годовом выражении по режимам")
    # Подпись ставим ВНУТРЬ полосы: снаружи у отрицательных она налезает
    # на названия режимов слева.
    span = max(abs(min(means)), abs(max(means)))
    ax1.set_xlim(-span * 1.25, span * 1.25)
    for i, (n, v) in enumerate(zip(names, means)):
        ax1.annotate(f"{v:+.0f}%   n={len(groups[n])}", xy=(v, i),
                     xytext=(-8 if v > 0 else 8, 0), textcoords="offset points",
                     va="center", ha="right" if v > 0 else "left",
                     fontsize=9, color="#ffffff", fontweight="bold")

    vols = [100 * np.sqrt(lib.TRADING_DAYS) * groups[n].std() for n in names]
    ax2.barh(range(4), vols, color=style.TEXT_2, alpha=0.75, zorder=3)
    ax2.set_yticks(range(4), ["" for _ in names])
    ax2.tick_params(axis="y", length=0)
    ax2.xaxis.set_major_locator(plt.MaxNLocator(5, integer=True))
    ax2.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    style.tidy(ax2, grid_axis="x")
    ax2.set_title("Волатильность тех же режимов")
    ax2.invert_yaxis()
    for i, v in enumerate(vols):
        ax2.annotate(f"{v:.0f}%", xy=(v, i), xytext=(-8, 0),
                     textcoords="offset points", va="center", ha="right",
                     fontsize=9, color="#ffffff", fontweight="bold")

    style.caption(fig, SRC)
    fig.savefig(out / "08_regimes.png", bbox_inches="tight")
    plt.close(fig)

    up = groups["Выше 200 дней,\nспокойно"]
    dn = groups["Ниже 200 дней,\nштормит"]
    note(f"Режим решает: выше 200-дневной в спокойном рынке золото давало "
         f"{100*lib.TRADING_DAYS*up.mean():+.0f} % годовых, ниже неё в шторм — "
         f"{100*lib.TRADING_DAYS*dn.mean():+.0f} %. Это главный довод за фильтр тренда "
         "в любой стратегии по золоту.")


# -------------------------------------------------- 8. золото и серебро

def chart_ratio(p: pd.DataFrame, out: Path) -> None:
    both = p[[GOLD, "SI=F"]].dropna()
    ratio = both[GOLD] / both["SI=F"]

    fig, ax = plt.subplots(figsize=(11, 4.4))
    ax.plot(ratio.index, ratio.values, color=BY_SYMBOL[GOLD], zorder=3)
    med = float(ratio.median())
    ax.axhline(med, color=style.TEXT_2, linewidth=1.2, linestyle="--", zorder=2)
    ax.annotate(f"медиана {med:.0f}", xy=(ratio.index[int(len(ratio)*0.03)], med),
                xytext=(0, 7), textcoords="offset points", fontsize=9, color=style.TEXT_2)
    style.tidy(ax)
    ax.set_title("Сколько унций серебра стоит унция золота")
    ax.set_ylabel("Отношение")
    style.label_end(ax, ratio.index[-1], ratio.iloc[-1], f"{ratio.iloc[-1]:.0f}",
                    BY_SYMBOL[GOLD])
    style.caption(fig, SRC + "  Высокое отношение — бегство в защиту, низкое — промышленный спрос и риск-он.")
    fig.savefig(out / "09_gold_silver_ratio.png", bbox_inches="tight")
    plt.close(fig)

    numbers["золото_серебро"] = round(float(ratio.iloc[-1]), 1)
    pct = 100 * float((ratio < ratio.iloc[-1]).mean())
    note(f"Отношение золото/серебро {ratio.iloc[-1]:.0f} — выше него значение было "
         f"лишь {100-pct:.0f} % времени.")


# --------------------------------------------------------- 9. последний год

def chart_recent(p: pd.DataFrame, out: Path) -> None:
    g = p[GOLD].dropna().iloc[-500:]
    r = g.pct_change()

    fig, ax = plt.subplots(figsize=(11, 4.6))
    ax.plot(g.index, g.values, color=BY_SYMBOL[GOLD], zorder=3)
    style.money_axis(ax)
    style.tidy(ax)
    ax.set_title("Золото за последние два года: разворот после пика января 2026")
    ax.set_ylabel("Доллары за унцию")

    peak_i = g.idxmax()
    ax.scatter([peak_i], [g.loc[peak_i]], s=40, color=style.NEG, zorder=5)
    ax.annotate(f"{g.loc[peak_i]:,.0f}".replace(",", " "), xy=(peak_i, g.loc[peak_i]),
                xytext=(0, 10), textcoords="offset points", fontsize=10,
                color=style.NEG, fontweight="bold", ha="center")
    style.label_end(ax, g.index[-1], g.iloc[-1], f"{g.iloc[-1]:,.0f}".replace(",", " "),
                    BY_SYMBOL[GOLD])

    worst = r.idxmin()
    ax.annotate(f"худший день {100*r.min():.1f} %", xy=(worst, g.loc[worst]),
                xytext=(10, -26), textcoords="offset points", fontsize=9,
                color=style.TEXT_2,
                arrowprops=dict(arrowstyle="-", color=MID_LINE, linewidth=1))

    style.caption(fig, SRC)
    fig.savefig(out / "10_recent.png", bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser(description="Предварительный разбор рядов")
    ap.add_argument("--out", default=str(lib.ROOT / "charts"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    style.setup()
    df, log = lib.load_daily()
    p = lib.aligned(df, anchor=GOLD)

    print("Подготовка данных:")
    for k, v in log.items():
        print(f"  {k}: {v}")

    print("\nНаходки:")
    chart_history(p, out)
    chart_returns(p, out)
    chart_volatility(p, out)
    chart_correlations(p, out)
    chart_corr_matrix(p, out)
    chart_seasonality(p, out)
    chart_autocorr(p, out)
    chart_regimes(p, out)
    chart_ratio(p, out)
    chart_recent(p, out)

    (out / "eda.json").write_text(
        json.dumps({"числа": numbers, "находки": findings}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"\nГрафиков сохранено: {len(list(out.glob('*.png')))} в {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
