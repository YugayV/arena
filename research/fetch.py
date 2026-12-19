#!/usr/bin/env python3
"""
Загрузка настоящих котировок с Yahoo Finance.

Запуск: python3 research/fetch.py [--out research/data]

Почему именно этот источник. Нам нужна история, а не последняя цена:
обучать модель на выдуманном ряде бессмысленно, а демо-генератор в
tools/arena_admin.py рисует случайное блуждание — на нём любая модель
покажет ровно ноль, и это не будет новостью.

Что забираем и зачем:

  GC=F        золото, фьючерс COMEX — основной инструмент разбора
  XAUUSD=X    спот золота — им торгуют участники турнира
  SI=F        серебро — нужно для отношения золото/серебро
  DX-Y.NYB    индекс доллара — главный встречный фактор для золота
  ^TNX        доходность десятилеток США — через неё считаем реальную ставку
  ^GSPC       S&P 500 — риск-он/риск-офф
  ^VIX        страх на рынке акций
  EURUSD=X    валюта, второй инструмент площадки
  BTC-USD     крипта: круглосуточный ряд, иной режим волатильности

Про время. Yahoo отдаёт отметки в секундах UTC. Для дневных свечей это
полночь биржевого часового пояса, а не UTC, поэтому дату берём в
часовом поясе биржи — иначе дневная свеча уезжает на сутки.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"

# тикер -> (понятное имя, группа)
SYMBOLS = {
    "GC=F":     ("Золото, фьючерс COMEX", "металлы"),
    "XAUUSD=X": ("Золото, спот",          "металлы"),
    "SI=F":     ("Серебро, фьючерс",      "металлы"),
    "DX-Y.NYB": ("Индекс доллара",        "валюты"),
    "^TNX":     ("Доходность UST 10 лет", "ставки"),
    "^GSPC":    ("S&P 500",               "акции"),
    "^VIX":     ("VIX",                   "акции"),
    "EURUSD=X": ("EUR/USD",               "валюты"),
    "BTC-USD":  ("Bitcoin",               "крипта"),
}


def fetch(symbol: str, rng: str, interval: str, tries: int = 4) -> dict:
    """Один запрос к Yahoo. Сеть моргает, поэтому повторяем с паузой."""
    url = BASE + urllib.parse.quote(symbol) + "?" + urllib.parse.urlencode(
        {"range": rng, "interval": interval, "includePrePost": "false"})
    last = ""
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read())
        except Exception as e:                                   # noqa: BLE001
            last = str(e)
            time.sleep(2 * (n + 1))
    raise RuntimeError(f"{symbol} {interval}: {last}")


def to_frame(payload: dict, symbol: str) -> pd.DataFrame:
    """Ответ Yahoo -> таблица. Пустые свечи выбрасываем, а не заполняем."""
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise RuntimeError(f"{symbol}: {chart['error']}")
    res = (chart.get("result") or [None])[0]
    if not res:
        raise RuntimeError(f"{symbol}: пустой ответ")

    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    tzname = (res.get("meta") or {}).get("exchangeTimezoneName") or "UTC"

    df = pd.DataFrame({
        "ts": ts,
        "open": q.get("open"),
        "high": q.get("high"),
        "low": q.get("low"),
        "close": q.get("close"),
        "volume": q.get("volume"),
    })

    # Yahoo оставляет дыры как null — на выходные и праздники. Свеча без
    # цены закрытия бесполезна: подставлять в неё соседнюю — значит
    # придумывать сделку, которой не было.
    df = df.dropna(subset=["close"]).reset_index(drop=True)

    dt = pd.to_datetime(df["ts"], unit="s", utc=True)
    df["utc"] = dt
    df["date"] = dt.dt.tz_convert(tzname).dt.date
    df["symbol"] = symbol
    return df[["symbol", "date", "utc", "open", "high", "low", "close", "volume"]]


def sanity(df: pd.DataFrame, symbol: str) -> list[str]:
    """Проверки, после которых данным можно верить."""
    out = []
    if df.empty:
        return [f"{symbol}: ряд пуст"]

    bad_hl = int((df["high"] < df["low"]).sum())
    if bad_hl:
        out.append(f"{symbol}: {bad_hl} свечей с high < low")

    hi = df[["open", "close"]].max(axis=1)
    lo = df[["open", "close"]].min(axis=1)
    if int((df["high"] < hi - 1e-9).sum()) or int((df["low"] > lo + 1e-9).sum()):
        out.append(f"{symbol}: тело свечи выходит за тень")

    if int((df["close"] <= 0).sum()):
        out.append(f"{symbol}: неположительная цена")

    dup = int(df["date"].duplicated().sum())
    if dup:
        out.append(f"{symbol}: {dup} повторов даты")

    # скачок больше 25% за день на дневках почти всегда склейка контракта,
    # а не движение рынка
    n_jump = int((df["close"].pct_change().abs() > 0.25).sum())
    if n_jump:
        out.append(f"{symbol}: {n_jump} скачков > 25% за свечу — проверьте склейку")

    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Загрузка котировок с Yahoo Finance")
    ap.add_argument("--out", default="research/data", help="куда класть CSV")
    ap.add_argument("--range", default="25y", help="глубина дневной истории")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    daily: list[pd.DataFrame] = []
    hourly: list[pd.DataFrame] = []
    warnings: list[str] = []

    for sym, (name, group) in SYMBOLS.items():
        try:
            d = to_frame(fetch(sym, args.range, "1d"), sym)
            d["name"], d["group"] = name, group
            daily.append(d)
            warnings += sanity(d, sym)
            print(f"  {sym:10} дневных {len(d):6}  {d['date'].min()} .. {d['date'].max()}")
        except Exception as e:                                   # noqa: BLE001
            print(f"  {sym:10} ПРОВАЛ дневных: {e}", file=sys.stderr)
            warnings.append(f"{sym}: дневные не получены — {e}")

        # Часовые Yahoo отдаёт максимум за 730 дней. Больше не просим:
        # лишний запрос вернёт ошибку, а не укороченный ряд.
        try:
            h = to_frame(fetch(sym, "730d", "1h"), sym)
            h["name"], h["group"] = name, group
            hourly.append(h)
            print(f"  {sym:10} часовых {len(h):6}")
        except Exception as e:                                   # noqa: BLE001
            print(f"  {sym:10} часовых нет: {e}", file=sys.stderr)

        time.sleep(0.4)          # не частим: источник бесплатный

    if not daily:
        print("Ни одного ряда не загружено.", file=sys.stderr)
        return 1

    dd = pd.concat(daily, ignore_index=True)
    dd.to_csv(out / "daily.csv", index=False)
    print(f"\nЗаписано {out/'daily.csv'}: {len(dd)} строк, {dd['symbol'].nunique()} инструментов")

    if hourly:
        hh = pd.concat(hourly, ignore_index=True)
        hh.to_csv(out / "hourly.csv", index=False)
        print(f"Записано {out/'hourly.csv'}: {len(hh)} строк")

    meta = {
        "fetched_utc": datetime.now(timezone.utc).isoformat(),
        "source": "Yahoo Finance chart API",
        "symbols": {k: {"name": v[0], "group": v[1]} for k, v in SYMBOLS.items()},
        "warnings": warnings,
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    if warnings:
        print("\nЗамечания к данным:")
        for w in warnings:
            print("  ·", w)
    else:
        print("\nПроверки данных прошли без замечаний.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
