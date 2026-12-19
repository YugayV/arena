#!/usr/bin/env python3
"""
Выгрузка реальных часовых свечей в CSV для движка KHUSA.

Запуск: python3 research/export_khusa.py [--symbol GC=F] [--tf H4]

Зачем отдельный шаг. Движок разметки живёт в web/khusa.js и читает CSV
через web/csv.js — тот же разбор, что и дашборд. Чтобы проверить нашу
собственную стратегию на настоящем золоте, достаточно положить данные в
тот формат, который движок уже умеет читать: ничего переписывать не надо,
и проверяется ровно то, что работает на площадке.

Четырёхчасовые свечи собираются из часовых. Граница периода берётся от
полуночи UTC, чтобы она не зависела от часового пояса брокера.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

import lib


def resample(h: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Часовые -> более крупный период. Правила склейки стандартные."""
    g = h.set_index("utc").resample(rule, origin="epoch", label="left", closed="left")
    out = g.agg(open=("open", "first"), high=("high", "max"),
                low=("low", "min"), close=("close", "last"),
                volume=("volume", "sum"))
    return out.dropna(subset=["close"]).reset_index()


def main() -> int:
    ap = argparse.ArgumentParser(description="CSV для движка KHUSA")
    ap.add_argument("--symbol", default="GC=F")
    ap.add_argument("--tf", default="H4", choices=["H1", "H4", "D1"])
    ap.add_argument("--out", default=str(lib.ROOT / "data"))
    args = ap.parse_args()

    src = lib.DATA / ("daily.csv" if args.tf == "D1" else "hourly.csv")
    df = pd.read_csv(src)
    df = df[df["symbol"] == args.symbol].copy()
    if df.empty:
        print(f"Нет данных по {args.symbol} в {src}")
        return 1

    df["utc"] = pd.to_datetime(df["utc"], utc=True)
    df = df.sort_values("utc")

    if args.tf == "H4":
        df = resample(df, "4h")
    elif args.tf == "H1":
        df = df[["utc", "open", "high", "low", "close", "volume"]]
    else:
        df = df.rename(columns={"date": "utc"})[["utc", "open", "high", "low",
                                                 "close", "volume"]]

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    name = args.symbol.replace("=", "").replace("^", "") + f"_{args.tf}.csv"
    path = out / name

    res = pd.DataFrame({
        # ISO-8601 с минутами: csv.js разбирает такой формат без догадок
        "time": pd.to_datetime(df["utc"]).dt.strftime("%Y-%m-%dT%H:%M"),
        "open": df["open"].round(2),
        "high": df["high"].round(2),
        "low": df["low"].round(2),
        "close": df["close"].round(2),
        "volume": df["volume"].fillna(0).astype("int64"),
    })
    res.to_csv(path, index=False)

    print(f"{path}: {len(res)} свечей {args.tf}, "
          f"{res['time'].iloc[0]} .. {res['time'].iloc[-1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
