#!/usr/bin/env node
/**
 * Подбор параметров движка KHUSA на реальных данных.
 *
 * Запуск:
 *   node research/khusa_tune.mjs research/data/GCF_H1.csv
 *   node research/khusa_tune.mjs research/data/GCF_H4.csv --min 12
 *
 * ПОЧЕМУ НЕ ХВАТИЛО ПРОСТОГО ПЕРЕБОРА ПАРАМЕТРОВ
 *
 * Движок на реальном золоте сдвигал уровни три раза за два года, и вторая
 * же зона растянулась на весь диапазон: 2541 .. 5627 долларов. Причина не
 * в настройках, а в устройстве: направление задаётся один раз завершённой
 * первой парой INITIAL, и дальше currentSL больше не переставляется.
 * В web/khusa.js это сказано прямо — мост «авто-confirm → master» отключён
 * намеренно, как в оригинальном индикаторе.
 *
 * Для ИНДИКАТОРА это правильно: трейдер сам ставит пару якорей и читает по
 * ним структуру. Но генератором сигналов такой движок быть не может — одна
 * разметка на два года даёт одну сделку с риском в тысячу долларов на унцию.
 *
 * Поэтому сам движок здесь не трогается: web/khusa.js обязан остаться
 * построчным переносом Pine, на этом держатся и дашборд, и приложение к
 * TradingView. Меняется то, КАК его запускают: разметка переставляется
 * заново каждые step свечей — так же, как это делает человек.
 *
 * ВТОРАЯ ПРАВКА: ИСПОЛНЕНИЕ ЛИМИТКИ
 *
 * Старое условие требовало, чтобы свеча НАКРЫЛА уровень входа
 * (low <= entry <= high). Если цена перепрыгнула уровень на открытии,
 * настоящая лимитка исполнилась бы сразу, а в расчёте сделка не
 * открывалась вовсе. Отсюда и странность, замеченная в разборе: вход на
 * 0,33 исполнялся РЕЖЕ, чем вход на 0,50, хотя откат там мельче.
 */

import { readFileSync, writeFileSync } from 'fs';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const { runKhusa } = require('../web/khusa.js');
const { parseCandles } = require('../web/csv.js');

const argv = process.argv.slice(2);
const file = argv.find((a) => !a.startsWith('--')) || 'research/data/GCF_H1.csv';
const flag = (n, d) => {
  const i = argv.indexOf('--' + n);
  return i >= 0 && argv[i + 1] !== undefined ? Number(argv[i + 1]) : d;
};
const str = (n, d) => {
  const i = argv.indexOf('--' + n);
  return i >= 0 && argv[i + 1] !== undefined ? argv[i + 1] : d;
};

const TOP = flag('top', 12);
const MIN_TRADES = flag('min', 20);
const SPREAD = flag('spread', 0.30);
const LOOK = flag('look', 400);     // сколько свечей ждём сигнал после перестановки
const MAX_TIMEOUT = flag('maxtimeout', 0.4);   // предел доли выходов по времени
const OUT = str('out', '');

const { candles } = parseCandles(readFileSync(file, 'utf8'));

/* ------------------------------------------------- переставляемая разметка */

function anchorsIn(c, a, b) {
  let sh = a, sl = a;
  for (let i = a + 1; i < b; i++) {
    if (c[i].h > c[sh].h) sh = i;
    if (c[i].l < c[sl].l) sl = i;
  }
  return { sh, sl };
}

/**
 * Все сигналы при разметке, переставляемой каждые step свечей.
 *
 * Зависит только от окна и двух уровней FIB — от параметров сделки нет.
 * Поэтому считается один раз на каждое сочетание (window, fib1, fib2),
 * а дальше перебор входов и стопов идёт по готовому списку.
 */
function signalsFor(c, { window: W, step, fib1, fib2 }) {
  const out = [];
  let lastBar = -1;

  for (let pos = W; pos < c.length - 5; pos += step) {
    const from = pos - W;
    const { sh, sl } = anchorsIn(c, from, pos);
    const slice = c.slice(from, Math.min(from + W + LOOK, c.length));
    const st = runKhusa(slice, sh - from, sl - from,
                        { trace: true, fib50: fib1, fib618: fib2 });
    if (!st || !st.trace) continue;

    let p = null, q = null, d = 0;
    for (let i = 0; i < st.trace.length; i++) {
      const tr = st.trace[i];
      const moved = p !== null && (tr.sh !== p || tr.sl !== q || tr.dir !== d);
      p = tr.sh; q = tr.sl; d = tr.dir;

      if (i < W || !moved || tr.dir === 0) continue;
      if (!Number.isFinite(tr.sh) || !Number.isFinite(tr.sl) || tr.sh <= tr.sl) continue;

      const at = from + i;
      if (at <= lastBar) break;                 // уже есть сигнал с этой свечи
      out.push({ at, sh: tr.sh, sl: tr.sl, dir: tr.dir });
      lastBar = at;
      break;                                     // с одной разметки — один сигнал
    }
  }
  return out;
}

/* --------------------------------------------------------------- симуляция */

function simulate(c, signals, cfg) {
  const trades = [];
  let busyUntil = -1;
  let planned = 0;

  for (const sg of signals) {
    if (sg.at <= busyUntil) continue;            // пока сделка открыта, сигналы пропускаем

    const R = sg.sh - sg.sl;
    if (!(R > 0)) continue;
    // Зона шире четверти цены — это не структура, а весь диапазон истории.
    if (R / c[sg.at].c > cfg.maxZone) continue;

    const long = sg.dir === 1;
    const entry = long ? sg.sh - cfg.entryFib * R : sg.sl + cfg.entryFib * R;
    const stop = long ? sg.sl - (cfg.buffer / 100) * R : sg.sh + (cfg.buffer / 100) * R;
    const risk0 = Math.abs(entry - stop);
    if (!(risk0 > 0)) continue;

    // Цель. Экстремум зоны (tp1) годится только при глубоком входе: если
    // входить у самого края, до цели не остаётся расстояния вовсе, и
    // правило вырождается. Поэтому рядом проверяется цель, заданная
    // кратностью риска — она осмысленна при любой глубине входа.
    let target;
    if (cfg.target === 'tp1') target = long ? sg.sh : sg.sl;
    else if (cfg.target === 'tp2') target = long ? sg.sh + 0.272 * R : sg.sl - 0.272 * R;
    else {
      const k = Number(cfg.target.slice(1));          // 'r2' -> 2
      target = long ? entry + k * risk0 : entry - k * risk0;
    }

    // Цель, оказавшаяся по ту сторону входа, — вырожденный план.
    if (long ? target <= entry : target >= entry) continue;

    planned++;
    const res = runTrade(c, sg.at, { long, entry, stop, target }, cfg);
    if (res.trade) trades.push({ ...res.trade, at: sg.at });
    busyUntil = res.until;
  }
  trades.planned = planned;
  return trades;
}

function runTrade(c, signalBar, plan, cfg) {
  const dir = plan.long ? 1 : -1;

  for (let i = signalBar + 1; i < c.length; i++) {
    const bar = c[i];

    // Лимитка исполняется по уровню ИЛИ ЛУЧШЕ. Если открытие уже за
    // уровнем — сделка открывается по открытию, а не пропускается.
    let fillPrice = null;
    if (dir > 0) {
      if (bar.o <= plan.entry) fillPrice = bar.o;
      else if (bar.l <= plan.entry) fillPrice = plan.entry;
    } else {
      if (bar.o >= plan.entry) fillPrice = bar.o;
      else if (bar.h >= plan.entry) fillPrice = plan.entry;
    }

    if (fillPrice === null) {
      if (i - signalBar >= cfg.expiry) return { trade: null, until: i };
      continue;
    }

    const risk = Math.abs(fillPrice - plan.stop);
    if (!(risk > 0)) return { trade: null, until: i };

    for (let j = i; j < c.length; j++) {
      const b = c[j];
      const hitStop = dir > 0 ? b.l <= plan.stop : b.h >= plan.stop;
      const hitTp = dir > 0 ? b.h >= plan.target : b.l <= plan.target;

      let exit = null;
      if (hitStop) exit = { price: plan.stop, why: 'stop' };      // худший случай
      else if (hitTp) exit = { price: plan.target, why: 'target' };
      else if (j - i >= cfg.maxHold) exit = { price: b.c, why: 'timeout' };

      if (exit) {
        const gross = (exit.price - fillPrice) * dir;
        return {
          trade: { side: dir > 0 ? 'buy' : 'sell', exit: exit.why,
                   r: (gross - SPREAD) / risk, bars: j - i },
          until: j,
        };
      }
    }
    return { trade: null, until: c.length };
  }
  return { trade: null, until: c.length };
}

/* ----------------------------------------------------------------- метрики */

function score(trades) {
  const n = trades.length;
  const fillRate = trades.planned ? n / trades.planned : 0;
  if (!n) return { n: 0, fillRate, timeoutRate: 0, winrate: 0, expectancy: 0,
                   totalR: 0, maxDD: 0, pf: 0, t: 0 };

  const rs = trades.map((t) => t.r);
  // Доля выходов по времени — главный признак подделки. Если сделки
  // закрываются не стопом и не целью, а истечением срока, значит правило
  // входа и уровни ни при чём: мы просто держим позицию фиксированный
  // срок и получаем дрейф рынка. Такой набор не является стратегией.
  const timeouts = trades.filter((t) => t.exit === 'timeout').length;
  const wins = rs.filter((r) => r > 0);
  const losses = rs.filter((r) => r <= 0);
  const total = rs.reduce((a, b) => a + b, 0);

  let eq = 0, peak = 0, dd = 0;
  for (const r of rs) { eq += r; peak = Math.max(peak, eq); dd = Math.max(dd, peak - eq); }

  const mean = total / n;
  const sd = Math.sqrt(rs.reduce((a, r) => a + (r - mean) ** 2, 0) / Math.max(n - 1, 1));

  return {
    n, fillRate, timeoutRate: timeouts / n,
    winrate: wins.length / n, expectancy: mean, totalR: total, maxDD: dd,
    pf: losses.length
      ? wins.reduce((a, b) => a + b, 0) / Math.abs(losses.reduce((a, b) => a + b, 0))
      : Infinity,
    t: sd > 0 ? mean / (sd / Math.sqrt(n)) : 0,
  };
}

/* ------------------------------------------------------------------ перебор */

const GRID = {
  window: [120, 250],
  step: [40, 80],
  fib1: [45, 50, 51, 61.8],
  fib2: [45, 50, 61.8],
  entryFib: [0, 0.1, 0.236, 0.382, 0.5, 0.705],
  buffer: [5, 10],
  expiry: [10, 30, 60],
  maxHold: [150],
  maxZone: [0.25],
  target: ['tp1', 'tp2', 'r1.5', 'r2', 'r3'],
};

function* combos(grid) {
  const keys = Object.keys(grid);
  const idx = keys.map(() => 0);
  for (;;) {
    yield Object.fromEntries(keys.map((k, i) => [k, grid[k][idx[i]]]));
    let p = keys.length - 1;
    while (p >= 0 && ++idx[p] >= grid[keys[p]].length) { idx[p] = 0; p--; }
    if (p < 0) return;
  }
}

/* --------------------------------------------------------------------- ход */

const half = Math.floor(candles.length / 2);
const trainC = candles.slice(0, half);
const testC = candles.slice(half);

console.log(`Файл: ${file}`);
console.log(`Свечей: ${candles.length}  (обучение ${trainC.length}, проверка ${testC.length})`);
console.log(`Период: ${new Date(candles[0].t).toISOString().slice(0, 10)} — ` +
            `${new Date(candles[candles.length - 1].t).toISOString().slice(0, 10)}`);
console.log(`Спред: ${SPREAD}\n`);

// сигналы зависят только от разметки — считаем один раз на набор
const sigCache = new Map();
const sigKey = (c) => `${c.window}|${c.step}|${c.fib1}|${c.fib2}`;
const getSignals = (data, tag, cfg) => {
  const k = tag + '|' + sigKey(cfg);
  if (!sigCache.has(k)) sigCache.set(k, signalsFor(data, cfg));
  return sigCache.get(k);
};

const rows = [];
let tried = 0, rejectedTimeout = 0;
for (const cfg of combos(GRID)) {
  tried++;
  const s = simulate(trainC, getSignals(trainC, 'tr', cfg), cfg);
  if (s.length < MIN_TRADES) continue;
  const sc = score(s);
  // Набор, где больше MAX_TIMEOUT выходов по времени, отбрасываем сразу:
  // его результат создаёт не стратегия, а длительность удержания.
  if (sc.timeoutRate > MAX_TIMEOUT) { rejectedTimeout++; continue; }
  rows.push({ cfg, train: sc });
}

const sigCounts = [...sigCache.entries()]
  .filter(([k]) => k.startsWith('tr|')).map(([, v]) => v.length);
console.log(`Перебрано сочетаний: ${tried}`);
console.log(`Сигналов на обучающей половине: от ${Math.min(...sigCounts)} до ${Math.max(...sigCounts)} ` +
            `(зависит от окна разметки и FIB)`);
console.log(`Отброшено за выходы по времени (>${(100 * MAX_TIMEOUT).toFixed(0)} %): ${rejectedTimeout}`);
console.log(`Наборов с ${MIN_TRADES}+ сделками и живыми стопами/целями: ${rows.length}\n`);

if (!rows.length) {
  console.log(`Ни одно сочетание не дало ${MIN_TRADES} сделок на обучающей половине.`);
  console.log('Движок даёт слишком редкие сигналы даже с переставляемой разметкой.');
  process.exit(0);
}

rows.sort((a, b) => b.train.expectancy - a.train.expectancy);

const head = 'окно шаг  FIB1  FIB2  вход   буф срок цель  сделок исполн по_врем винрейт  ожид.R   итогR';
console.log(`=== ЛУЧШИЕ ${TOP} НА ОБУЧАЮЩЕЙ ПОЛОВИНЕ ===`);
console.log('Это ещё не результат: лучшая строка из сотен найдётся и в чистом шуме.\n');
console.log(head);
for (const r of rows.slice(0, TOP)) console.log(fmt(r.cfg, r.train));

console.log('\n=== ТЕ ЖЕ НАБОРЫ НА ВТОРОЙ ПОЛОВИНЕ, КОТОРУЮ НЕ ВИДЕЛИ ===\n');
console.log(head);
const checked = [];
for (const r of rows.slice(0, TOP)) {
  const te = score(simulate(testC, getSignals(testC, 'te', r.cfg), r.cfg));
  checked.push({ ...r, test: te });
  console.log(fmt(r.cfg, te));
}

const held = checked.filter((r) => r.test.n >= Math.max(8, MIN_TRADES / 2) &&
                                   r.test.expectancy > 0);
console.log(`\nИз ${Math.min(TOP, rows.length)} лучших наборов плюс на проверке сохранили: ${held.length}`);

let best = null;
if (held.length) {
  best = held.sort((a, b) => b.test.expectancy - a.test.expectancy)[0];
  console.log('\nЛучший по проверочной половине:');
  console.log('  ' + JSON.stringify(best.cfg));
  console.log(`  обучение: сделок ${best.train.n}, винрейт ${(100 * best.train.winrate).toFixed(0)} %, ` +
              `ожидание ${best.train.expectancy.toFixed(3)} R, итог ${best.train.totalR.toFixed(1)} R`);
  console.log(`  проверка: сделок ${best.test.n}, винрейт ${(100 * best.test.winrate).toFixed(0)} %, ` +
              `ожидание ${best.test.expectancy.toFixed(3)} R, итог ${best.test.totalR.toFixed(1)} R`);
  console.log(`  устойчивость на проверке: t = ${best.test.t.toFixed(2)} ` +
              `(ниже 2 — отличить от случайности нельзя)`);
} else {
  console.log('\nНи один набор не удержал плюс на второй половине.');
  console.log('Значит, найденные настройки описывали первую половину истории,');
  console.log('а не свойство рынка. В работу их брать нельзя.');
}

if (OUT) {
  writeFileSync(OUT, JSON.stringify({
    файл: file, свечей: candles.length,
    перебрано: tried, наборов_с_достаточным_числом_сделок: rows.length,
    лучшие: checked.map((r) => ({ параметры: r.cfg, обучение: r.train, проверка: r.test })),
    удержали_плюс: held.length,
    лучший: best ? { параметры: best.cfg, обучение: best.train, проверка: best.test } : null,
  }, null, 2), 'utf8');
  console.log(`\nПодробности: ${OUT}`);
}

function fmt(cfg, s) {
  return [
    String(cfg.window).padEnd(4),
    String(cfg.step).padEnd(4),
    String(cfg.fib1).padEnd(5),
    String(cfg.fib2).padEnd(5),
    String(cfg.entryFib).padEnd(6),
    String(cfg.buffer).padEnd(3),
    String(cfg.expiry).padEnd(4),
    cfg.target.padEnd(5),
    String(s.n).padStart(6),
    (100 * s.fillRate).toFixed(0).padStart(5) + '%',
    (100 * s.timeoutRate).toFixed(0).padStart(6) + '%',
    (100 * s.winrate).toFixed(0).padStart(7) + '%',
    (s.expectancy >= 0 ? '+' : '') + s.expectancy.toFixed(3).padStart(6),
    (s.totalR >= 0 ? '+' : '') + s.totalR.toFixed(1).padStart(7),
  ].join(' ');
}
