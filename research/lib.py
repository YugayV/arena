#!/usr/bin/env python3
"""
Общая основа разбора: загрузка, починка и метрики.

Здесь собрано всё, что должно считаться ОДИНАКОВО в разведке, в проверке
моделей и в проверке стратегий. Если метрику посчитать в трёх местах
по-разному, сравнение потеряет смысл, а разницу никто не заметит.

Главные решения, принятые по итогам проверки данных:

1. Золото и серебро берём с 2012 года. До 2012 в ряду GC=F от 2 до 35 %
   свечей невозможны: тело выходит за тень, а бывает и high < low.
   Чинить их нельзя — там нет цены, которую можно восстановить.

2. Объём по GC=F до 2020 года — не объём COMEX. Медиана 20–200 контрактов
   против настоящих 150 тысяч. Поэтому признаков из объёма по золоту нет
   вовсе: модель, обученная на таком ряде, выучит историю фида, а не рынка.

3. Мелкие нестыковки в EUR/USD (медиана 1,2 пункта, максимум 30) чиним
   расширением тени до тела. Это минимальная правка: экстремум на рынке
   был, Yahoo его не записал. Каждая правка считается и попадает в отчёт.

4. Признаки по чужим рынкам сдвинуты на день. Золото на COMEX
   рассчитывается в 13:30 по Нью-Йорку, а S&P 500 и VIX закрываются в
   16:00. Взять сегодняшнее закрытие S&P для прогноза золота, в которое
   входим по сегодняшнему расчёту, — это заглянуть на два с половиной
   часа вперёд. Такой признак выглядит сильным и в торговле не работает.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# С этой даты OHLC золота и серебра проверён и пригоден.
METALS_FROM = "2012-01-01"

# Объём в GC=F становится настоящим только отсюда.
GOLD_VOLUME_FROM = "2020-01-01"

TRADING_DAYS = 252


# --------------------------------------------------------------- загрузка

def repair(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Расширяет тень до тела. Возвращает таблицу и число правок."""
    df = df.copy()
    body_hi = df[["open", "close"]].max(axis=1)
    body_lo = df[["open", "close"]].min(axis=1)

    # сначала случай high < low — это заведомая путаница полей
    swap = df["high"] < df["low"]
    if swap.any():
        df.loc[swap, ["high", "low"]] = df.loc[swap, ["low", "high"]].values

    touched = ((df["high"] < body_hi - 1e-12) | (df["low"] > body_lo + 1e-12))
    df["high"] = df[["high", "open", "close"]].max(axis=1)
    df["low"] = df[["low", "open", "close"]].min(axis=1)
    return df, int(touched.sum() + swap.sum())


def load_daily(path: Path | None = None) -> tuple[pd.DataFrame, dict]:
    """Дневные ряды: почищенные, с обрезкой по проверенному окну."""
    path = path or (DATA / "daily.csv")
    raw = pd.read_csv(path, parse_dates=["date"])

    frames, log = [], {}
    for sym, s in raw.groupby("symbol"):
        s = s.sort_values("date").drop_duplicates("date")

        if sym in ("GC=F", "SI=F"):
            before = len(s)
            s = s[s["date"] >= METALS_FROM]
            log[f"{sym}: отброшено до {METALS_FROM}"] = before - len(s)

        s, fixed = repair(s)
        if fixed:
            log[f"{sym}: починено свечей"] = fixed

        # Объём золота до 2020 года не настоящий — стираем, чтобы он не
        # попал в признаки по недосмотру.
        if sym == "GC=F":
            s.loc[s["date"] < GOLD_VOLUME_FROM, "volume"] = np.nan

        frames.append(s)

    df = pd.concat(frames, ignore_index=True).sort_values(["symbol", "date"])
    return df.reset_index(drop=True), log


def panel(df: pd.DataFrame, field: str = "close") -> pd.DataFrame:
    """Широкая таблица: строки — даты, столбцы — инструменты."""
    return df.pivot_table(index="date", columns="symbol", values=field)


def aligned(df: pd.DataFrame, anchor: str = "GC=F", field: str = "close",
            max_gap: int = 3) -> pd.DataFrame:
    """
    Панель на торговом календаре одного инструмента.

    Рынки закрываются в разные дни: у COMEX свои праздники, у Лондона
    свои, биткойн не закрывается вовсе. Если просто объединить даты,
    в строке за день, когда золото не торговалось, его цена будет
    пустой — и любое скользящее окно, задевшее такую строку, вернёт
    пустоту. Именно так ломается расчёт корреляций.

    Берём календарь золота и подтягиваем остальные ряды последним
    известным значением, но не глубже max_gap дней. Это не подгонка:
    в день, когда чужой рынок закрыт, последняя его цена и есть вся
    доступная информация. Дыра длиннее трёх дней — уже пропуск данных,
    такую строку честнее выбросить.
    """
    wide = panel(df, field)
    if anchor not in wide.columns:
        raise KeyError(f"нет инструмента {anchor}")

    idx = wide[anchor].dropna().index
    out = wide.reindex(idx)
    for c in out.columns:
        if c != anchor:
            out[c] = wide[c].reindex(wide.index).ffill(limit=max_gap).reindex(idx)
    return out


# ---------------------------------------------------------------- метрики

def max_drawdown(equity: pd.Series) -> float:
    """Просадка в долях от пика, положительное число."""
    peak = equity.cummax()
    return float((1 - equity / peak).max())


def sharpe(returns: pd.Series, periods: int = TRADING_DAYS) -> float:
    """Шарп без безрисковой ставки: сравниваем стратегии между собой."""
    r = returns.dropna()
    if len(r) < 2 or r.std() == 0:
        return 0.0
    return float(r.mean() / r.std() * np.sqrt(periods))


def sortino(returns: pd.Series, periods: int = TRADING_DAYS) -> float:
    r = returns.dropna()
    downside = r[r < 0]
    if len(downside) < 2 or downside.std() == 0:
        return 0.0
    return float(r.mean() / downside.std() * np.sqrt(periods))


def cagr(equity: pd.Series, periods: int = TRADING_DAYS) -> float:
    e = equity.dropna()
    if len(e) < 2 or e.iloc[0] <= 0:
        return 0.0
    years = len(e) / periods
    return float((e.iloc[-1] / e.iloc[0]) ** (1 / years) - 1)


def stats(returns: pd.Series, name: str = "",
          position: pd.Series | None = None) -> dict:
    """
    Единый набор цифр по ряду доходностей.

    Если передана позиция, доля прибыльных считается только по дням В
    РЫНКЕ. Иначе правило, которое стоит в стороне девять дней из десяти,
    выглядит так, будто оно ошибается девять раз из десяти, — а оно в эти
    дни просто не торговало.
    """
    r = returns.dropna()
    eq = (1 + r).cumprod()

    if position is not None:
        active = position.reindex(r.index).fillna(0) != 0
        rr = r[active]
        exposure = round(100 * float(active.mean()), 1)
    else:
        rr = r
        exposure = 100.0

    wins = rr[rr > 0]
    losses = rr[rr < 0]
    return {
        "стратегия": name,
        "дней": len(r),
        "в_рынке_%": exposure,
        "CAGR_%": round(100 * cagr(eq), 2),
        "Шарп": round(sharpe(r), 2),
        "Сортино": round(sortino(r), 2),
        "просадка_%": round(100 * max_drawdown(eq), 1),
        "доля_прибыльных_%": round(100 * len(wins) / max(len(rr), 1), 1),
        "профит-фактор": round(float(wins.sum() / abs(losses.sum())), 2)
                         if len(losses) and losses.sum() != 0 else float("inf"),
        "итог_×": round(float(eq.iloc[-1]), 2) if len(eq) else 1.0,
    }


def expected_max_sharpe(n_trials: int, n_obs: int,
                        periods: int = TRADING_DAYS) -> float:
    """
    Какой годовой Шарп даёт сам перебор, без всякого умения.

    Если прогнать девять стратегий по чистому шуму, лучшая из них всё
    равно покажет Шарп заметно выше нуля — просто потому, что она лучшая
    из девяти. Оценка Бейли и Лопеса де Прадо: ожидаемый максимум из
    n_trials независимых попыток равен z стандартных ошибок, где сама
    стандартная ошибка оценки Шарпа примерно 1/sqrt(n_obs) за период.
    В годовом выражении это z * sqrt(periods / n_obs).

    Результат — планка: всё, что ниже неё, находкой считать нельзя.
    """
    if n_trials < 2 or n_obs < 10:
        return 0.0
    euler = 0.5772156649
    z = (1 - euler) * _ppf(1 - 1 / n_trials) + euler * _ppf(1 - 1 / (n_trials * np.e))
    return float(z * np.sqrt(periods / n_obs))


def _ppf(p: float) -> float:
    from scipy.stats import norm
    return float(norm.ppf(p))


# ------------------------------------------------------------- оформление

def fmt_table(rows: list[dict], order: list[str] | None = None) -> str:
    """Таблица в текст — чтобы отчёт читался в терминале и в markdown."""
    if not rows:
        return "(пусто)"
    cols = order or list(rows[0].keys())
    widths = {c: max(len(str(c)), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    head = " | ".join(str(c).ljust(widths[c]) for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    body = "\n".join(" | ".join(str(r.get(c, "")).ljust(widths[c]) for c in cols)
                     for r in rows)
    return f"{head}\n{sep}\n{body}"
