import { clamp, ms } from './common.js';

// A shared edge moves with its neighbor. Dragging whole words preserves their
// duration, and trims only neighbors that the selection would otherwise overlap.
export function adjust(words, a, b, action, delta, duration) {
  const left = words[a - 1],
    first = words[a],
    last = words[b],
    right = words[b + 1];
  const min = left ? Math.min(left.end, ms(left.start + 0.01)) : 0;
  const max = right ? Math.max(right.start, ms(right.end - 0.01)) : Math.floor(duration * 1000) / 1000;
  const out = words.slice();
  let start = first.start,
    end = last.end;
  if (action === 'start') {
    start = clamp(ms(start + delta), min, Math.max(first.start, ms(first.end - 0.01)));
    out[a] = { ...first, start };
  } else if (action === 'end') {
    end = clamp(ms(end + delta), Math.min(last.end, ms(last.start + 0.01)), max);
    out[b] = { ...last, end };
  } else {
    delta = ms(clamp(delta, min - start, max - end));
    for (let i = a; i <= b; i++)
      out[i] = { ...words[i], start: ms(words[i].start + delta), end: ms(words[i].end + delta) };
    start = out[a].start;
    end = out[b].end;
  }
  if (left && (left.end > start || (action === 'start' && left.end === first.start)))
    out[a - 1] = { ...left, end: start };
  if (right && (right.start < end || (action === 'end' && right.start === last.end)))
    out[b + 1] = { ...right, start: end };
  return out;
}

export function nearest(words, t) {
  let low = 0,
    high = words.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (words[mid].end <= t) low = mid + 1;
    else high = mid;
  }
  if (low === words.length || (low > 0 && t - words[low - 1].end < words[low].start - t)) low--;
  return low;
}
