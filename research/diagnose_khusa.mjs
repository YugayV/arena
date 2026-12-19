#!/usr/bin/env node
/**
 * Диагностика движка KHUSA на реальных данных.
 *
 * Запуск: node research/diagnose_khusa.mjs research/data/GCF_H4.csv
 *
 * Отвечает на один вопрос: почему сигналов четыре за два года. Вариантов
 * два, и они требуют разных правок. Либо движок действительно редко
 * двигает уровни — тогда дело в разметке. Либо уровни двигаются часто, а
 * сигналы отбрасываются условиями бэктестера — тогда дело в нём.
 */

import { readFileSync } from 'fs';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const { runKhusa } = require('../web/khusa.js');
const { parseCandles } = require('../web/csv.js');

const file = process.argv[2] || 'research/data/GCF_H4.csv';
const { candles } = parseCandles(readFileSync(file, 'utf8'));
console.log(`Файл: ${file}, свечей: ${candles.length}`);

// те же якоря, что выбирает бэктестер: экстремумы первых anchorWindow свечей
const WIN = 100;
let shIdx = 0, slIdx = 0;
for (let i = 1; i < Math.min(WIN, candles.length); i++) {
  if (candles[i].h > candles[shIdx].h) shIdx = i;
  if (candles[i].l < candles[slIdx].l) slIdx = i;
}
console.log(`Якоря: SH #${shIdx}, SL #${slIdx}\n`);

const st = runKhusa(candles, shIdx, slIdx, { trace: true });
if (!st || !st.trace) { console.log('движок не вернул trace'); process.exit(1); }

/* ---------------------------------------------- как часто двигаются уровни */

let prevSH = null, prevSL = null, prevDir = 0;
let moves = 0, movesSH = 0, movesSL = 0, movesDir = 0;
const dirHist = new Map();
let finite = 0, shAboveSl = 0;
const movedBars = [];

for (let i = 0; i < st.trace.length; i++) {
  const tr = st.trace[i];
  dirHist.set(tr.dir, (dirHist.get(tr.dir) || 0) + 1);
  if (Number.isFinite(tr.sh) && Number.isFinite(tr.sl)) {
    finite++;
    if (tr.sh > tr.sl) shAboveSl++;
  }
  if (prevSH !== null) {
    const mSH = tr.sh !== prevSH, mSL = tr.sl !== prevSL, mD = tr.dir !== prevDir;
    if (mSH) movesSH++;
    if (mSL) movesSL++;
    if (mD) movesDir++;
    if (mSH || mSL || mD) { moves++; movedBars.push(i); }
  }
  prevSH = tr.sh; prevSL = tr.sl; prevDir = tr.dir;
}

console.log('--- движение уровней ---');
console.log(`сдвигов всего            ${moves}`);
console.log(`  из них SH / SL / dir   ${movesSH} / ${movesSL} / ${movesDir}`);
console.log(`свечей с конечными SH,SL ${finite} из ${st.trace.length}`);
console.log(`из них SH > SL           ${shAboveSl}`);
console.log('направление по свечам:   ' +
  [...dirHist.entries()].map(([k, v]) => `${k}: ${v}`).join(', '));

/* ------------------------------------- почему сдвиг не становится сигналом */

let rejDir = 0, rejNotFinite = 0, rejOrder = 0, ok = 0;
for (const i of movedBars) {
  const tr = st.trace[i];
  if (tr.dir === 0) { rejDir++; continue; }
  if (!Number.isFinite(tr.sh) || !Number.isFinite(tr.sl)) { rejNotFinite++; continue; }
  if (tr.sh <= tr.sl) { rejOrder++; continue; }
  ok++;
}
console.log('\n--- отсев сдвигов в бэктестере ---');
console.log(`направление не определено   ${rejDir}`);
console.log(`SH или SL не число          ${rejNotFinite}`);
console.log(`SH не выше SL               ${rejOrder}`);
console.log(`годных сигналов             ${ok}`);
console.log('(ещё часть теряется, пока открыта сделка — здесь не учтено)');

/* ------------------------------- где оказывается цена в момент сигнала */

console.log('\n--- положение цены к плану входа ---');
const EF = 0.705;
let above = 0, below = 0, inside = 0;
for (const i of movedBars) {
  const tr = st.trace[i];
  if (tr.dir === 0 || !Number.isFinite(tr.sh) || !Number.isFinite(tr.sl) || tr.sh <= tr.sl)
    continue;
  const R = tr.sh - tr.sl;
  const long = tr.dir === 1;
  const entry = long ? tr.sh - EF * R : tr.sl + EF * R;
  const px = candles[i].c;
  if (Math.abs(px - entry) < 1e-9) inside++;
  else if (px > entry) above++;
  else below++;
}
console.log(`цена ВЫШЕ уровня входа   ${above}`);
console.log(`цена НИЖЕ уровня входа   ${below}`);
console.log('Для покупки лимиткой ниже цены это норма. Если цена уже НИЖЕ');
console.log('уровня, настоящая лимитка исполнилась бы сразу, а бэктестер');
console.log('ждёт, пока свеча накроет уровень, и может не дождаться никогда.');

/* --------------------------------------------- первые сигналы подробно */

console.log('\n--- первые сигналы ---');
let shown = 0;
for (const i of movedBars) {
  const tr = st.trace[i];
  if (tr.dir === 0 || !Number.isFinite(tr.sh) || !Number.isFinite(tr.sl) || tr.sh <= tr.sl)
    continue;
  const R = tr.sh - tr.sl;
  const long = tr.dir === 1;
  const entry = long ? tr.sh - EF * R : tr.sl + EF * R;
  console.log(`#${i} ${long ? 'buy ' : 'sell'} зона ${tr.sl.toFixed(1)}..${tr.sh.toFixed(1)} ` +
    `(R=${R.toFixed(1)}) вход ${entry.toFixed(1)} цена ${candles[i].c.toFixed(1)}`);
  if (++shown >= 10) break;
}
