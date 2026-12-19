#!/usr/bin/env python3
"""
Единое оформление графиков.

Палитра взята из проверенного набора: слоты назначаются по порядку и не
переназначаются при смене состава рядов — цвет закреплён за сущностью, а
не за её местом в списке. Двойных осей здесь нет нигде: две величины
разного масштаба идут двумя панелями или приводятся к общей базе.
"""

from __future__ import annotations

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

# поверхность и тексты
SURFACE = "#ffffff"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"

# категориальные слоты в закреплённом порядке
S1_BLUE = "#257de0"
S2_ORANGE = "#f47230"
S3_AQUA = "#00b894"
S4_YELLOW = "#f2a600"
S5_MAGENTA = "#ee7fac"
S6_GREEN = "#008a17"
S7_VIOLET = "#6a4ce2"
SERIES = [S1_BLUE, S2_ORANGE, S3_AQUA, S4_YELLOW, S5_MAGENTA, S6_GREEN, S7_VIOLET]

# полярность: рост и падение. Середина — нейтральный серый, не третий цвет.
POS = S6_GREEN
NEG = "#d13438"
MID = "#9c9c9c"

# закрепление цвета за инструментом: состав графика меняется, цвет — нет
BY_SYMBOL = {
    "GC=F": S4_YELLOW,
    "SI=F": TEXT_2,
    "DX-Y.NYB": S1_BLUE,
    "^TNX": S2_ORANGE,
    "^GSPC": S3_AQUA,
    "^VIX": S5_MAGENTA,
    "EURUSD=X": S7_VIOLET,
    "BTC-USD": S6_GREEN,
}

RU_NAME = {
    "GC=F": "Золото",
    "SI=F": "Серебро",
    "DX-Y.NYB": "Индекс доллара",
    "^TNX": "Ставка UST 10 лет",
    "^GSPC": "S&P 500",
    "^VIX": "VIX",
    "EURUSD=X": "EUR/USD",
    "BTC-USD": "Bitcoin",
}


def setup() -> None:
    plt.rcParams.update({
        "figure.facecolor": SURFACE,
        "axes.facecolor": SURFACE,
        "savefig.facecolor": SURFACE,
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.titlesize": 13,
        "axes.titleweight": "bold",
        "axes.titlecolor": TEXT,
        "axes.labelcolor": TEXT_2,
        "axes.labelsize": 10,
        "text.color": TEXT,
        "xtick.color": TEXT_2,
        "ytick.color": TEXT_2,
        "xtick.labelsize": 9,
        "ytick.labelsize": 9,
        "axes.edgecolor": GRID,
        "axes.linewidth": 1.0,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "lines.linewidth": 2.0,
        "legend.frameon": False,
        "legend.fontsize": 9,
        "figure.dpi": 110,
    })


def tidy(ax, *, grid_axis: str = "y", spines: tuple = ("top", "right")) -> None:
    """Сетка уходит на задний план, лишние рамки убираются."""
    for s in spines:
        ax.spines[s].set_visible(False)
    ax.grid(True, axis=grid_axis, alpha=0.9, zorder=0)
    ax.set_axisbelow(True)


def label_end(ax, x, y, text, color, *, dx=8, fontsize=10, weight="bold"):
    """
    Подпись прямо у конца линии.

    Так личность ряда не держится на одном цвете: подпись читается и в
    чёрно-белой печати, и тем, кто не различает оттенки.
    """
    ax.annotate(text, xy=(x, y), xytext=(dx, 0), textcoords="offset points",
                color=color, fontsize=fontsize, fontweight=weight,
                va="center", ha="left", annotation_clip=False)


def pct_axis(ax, decimals: int = 0) -> None:
    ax.yaxis.set_major_formatter(FuncFormatter(
        lambda v, _: f"{v:.{decimals}f}%"))


def money_axis(ax) -> None:
    ax.yaxis.set_major_formatter(FuncFormatter(
        lambda v, _: f"{v:,.0f}".replace(",", " ")))


def caption(fig, text: str) -> None:
    """Источник и оговорки — частью картинки, а не подписи в чате."""
    fig.text(0.01, 0.005, text, fontsize=8, color=TEXT_2, ha="left", va="bottom")
