import test from 'node:test';
import assert from 'node:assert/strict';
import { adjust, nearest } from '../web/timing.js';
import { stamp } from '../web/common.js';

const words = [
  { text: 'One', start: 0.05, end: 0.4 },
  { text: 'two', start: 0.4, end: 0.6 },
  { text: 'three', start: 0.65, end: 0.9 },
  { text: 'four', start: 1, end: 1.4 },
];
test('dragging a shared edge also updates the neighbor, preserving undo data', () => {
  const out = adjust(words, 1, 1, 'start', 0.06, 1.55);
  assert.equal(out[1].start, 0.46);
  assert.equal(out[0].end, 0.46);
  assert.equal(words[0].end, 0.4);
  assert.equal(out[1].end, 0.6);
});
test('sliding a range preserves its internal pauses and word lengths', () => {
  const out = adjust(words, 1, 2, 'move', 0.05, 1.55);
  assert.deepEqual(
    out.map(({ start, end }) => [start, end]),
    [
      [0.05, 0.4],
      [0.45, 0.65],
      [0.7, 0.95],
      [1, 1.4],
    ],
  );
});
test('drags cannot cross or invert other words or exceed audio bounds', () => {
  for (let start = 0; start < words.length; start++) {
    for (let end = start; end < words.length; end++) {
      for (const op of ['move', 'start', 'end']) {
        for (const delta of [-99, -0.1, -0.001, 0, 0.001, 0.13, 99]) {
          const out = adjust(words, start, end, op, delta, 1.55);
          let last = 0;
          for (const w of out) {
            assert(w.start >= last);
            assert(w.end > w.start && w.end <= 1.55);
            last = w.end;
          }
        }
      }
    }
  }
});
test('nearest accounts for silence, long durations, and exact word boundaries', () => {
  assert.equal(nearest(words, 0), 0);
  assert.equal(nearest(words, 0.4), 1);
  assert.equal(nearest(words, 0.61), 1);
  assert.equal(nearest(words, 0.64), 2);
  assert.equal(nearest(words, 10), 3);
  assert.equal(stamp(3600.0996), '60:00.100');
});
