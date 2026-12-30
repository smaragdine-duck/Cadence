import { $, clamp, ms, escape, stamp, icon, toast } from './common.js';
import { adjust, nearest } from './timing.js';

function canvas(id) {
  const el = $(id),
    ctx = el.getContext('2d');
  const scale = window.devicePixelRatio || 1;
  const w = el.clientWidth,
    h = el.clientHeight;
  el.width = Math.round(w * scale);
  el.height = Math.round(h * scale);
  ctx.scale(scale, scale);
  return { ctx, w, h };
}

export class Timeline {
  audio = new Audio();
  from = 0;
  to = 0;
  anchor = 0;
  pos = 0;
  offset = 0;
  constructor(callbacks) {
    Object.assign(this, callbacks);
    const buttons = {
      prev: () => this.step(-1),
      next: () => this.step(1),
      play: () => this.toggle(),
      minus: () => this.zoom(-8),
      plus: () => this.zoom(8),
    };
    for (const [id, fn] of Object.entries(buttons)) $(id).onclick = fn;
    $('speed').onchange = () => {
      this.audio.playbackRate = +$('speed').value;
      $('rate').textContent = this.audio.playbackRate + '×';
    };
    $('zoom').oninput = () => this.zoom(0);
    $('timeline').onpointerdown = (e) => this.down(e);
    $('timeline').onwheel = (e) => {
      if (!this.p) return;
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        this.zoom(e.deltaY > 0 ? -4 : 4);
      } else if (Math.abs(e.deltaX) > Math.abs(e.deltaY) || e.shiftKey) {
        e.preventDefault();
        this.scroll(this.offset + (e.deltaX || e.deltaY) / this.scale);
      }
    };
    $('track').onpointerdown = (e) => this.scrub(e);
    $('track').onkeydown = (e) => {
      if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.stopPropagation();
        e.preventDefault();
        this.scroll(this.offset + (e.key === 'ArrowLeft' ? -1 : 1) * this.span * 0.25);
      }
    };
    this.audio.onpause = () => {
      if (!this.snippet) {
        this.playIcon(false);
        this.onPlaying(-1);
      }
    };
    this.audio.onplay = () => {
      this.playIcon(true);
      this.tick();
    };
    this.audio.onended = () => {
      if (this.p) {
        this.pos = this.until ? this.start : this.p.duration;
        this.until = null;
        this.cursor();
      }
    };
    new ResizeObserver(() => {
      if (this.p && this.width) this.render();
    }).observe($('timeline'));
  }
  get width() {
    return $('timeline').clientWidth;
  }
  get scale() {
    return this.width / this.span;
  }
  get maxOffset() {
    return Math.max(0, this.p.duration - this.span);
  }
  get words() {
    return this.p.words;
  }
  get start() {
    return this.words[this.from].start;
  }
  get end() {
    return this.words[this.to].end;
  }
  get maxZoom() {
    return Math.max(1, this.p.duration / 0.65);
  }
  reset() {
    this.pause();
    this.controller?.abort();
    this.p = null;
    this.audio.removeAttribute('src');
    this.audio.load();
    this.peaks = null;
  }
  open(p) {
    this.reset();
    this.p = p;
    this.lastHit = null;
    this.controller = new AbortController();
    const src = '/api/projects/' + p.id + '/audio';
    this.audio.src = src;
    this.audio.playbackRate = +$('speed').value;
    this.audio.defaultPlaybackRate = this.audio.playbackRate;
    $('duration').textContent = stamp(p.duration);
    this.span = Math.min(p.duration, clamp(this.width / 294, 1.6, 5.5));
    this.offset = 0;
    this.from = this.to = this.anchor = p.sample ? Math.min(6, p.words.length - 1) : 0;
    this.pos = p.sample ? ms((this.start + this.end) / 2) : 0;
    this.audio.currentTime = this.pos;
    this.onSelect(this.from, this.to, false);
    this.reveal(this.pos);
    this.render();
    this.loadWave(src, this.controller.signal);
  }
  async loadWave(src, signal) {
    try {
      const res = await fetch(src, { signal });
      if (!res.ok) throw Error();
      // PCM16 mono from the local worker. Save a peak every millisecond and
      // discard decoded bytes as we go, including for hour-long recordings.
      const reader = res.body.getReader();
      const peaks = new Uint16Array(Math.ceil(this.p.duration * 1000) + 1);
      let sample = 0,
        skip = 44,
        carry = -1,
        peak = 0,
        last = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (signal.aborted) return;
        if (done) break;
        let i = Math.min(skip, value.length);
        skip -= i;
        while (i < value.length) {
          if (carry === -1) carry = value[i++];
          if (i === value.length) break;
          const v = Math.abs(((value[i++] << 24) | (carry << 16)) >> 16);
          const j = sample++ >> 4;
          if (v > peaks[j]) peaks[j] = v;
          if (v > peak) peak = v;
          carry = -1;
        }
        this.peaks = peaks;
        this.peak = peak;
        if (performance.now() - last > 250) {
          this.wave();
          last = performance.now();
        }
      }
      this.wave();
    } catch (e) {
      if (!signal.aborted) toast('Couldn’t read the waveform. Reopen this file to retry.');
    }
  }
  wave() {
    const { ctx, w, h } = canvas('signal');
    if (!this.peaks || !w) return;
    const step = 3.5,
      px = 2.5;
    const peaks = this.peaks,
      scale = this.scale,
      ref = Math.max(this.peak, 20);
    const a = this.start,
      b = this.end;
    ctx.lineCap = 'round';
    ctx.lineWidth = px;
    for (let x = px / 2; x < w; x += step) {
      const t = this.offset + x / scale;
      const start = Math.floor(t * 1000),
        end = Math.min(peaks.length, Math.ceil((t + step / scale) * 1000));
      let max = 0;
      for (let i = start; i < end; i++) if (peaks[i] > max) max = peaks[i];
      const amp = Math.min(0.98, Math.pow(max / ref, 0.88)) * (h * 0.47);
      ctx.strokeStyle = t >= a && t <= b ? '#000000' : t < a ? '#424242' : '#858585';
      ctx.beginPath();
      ctx.moveTo(x, h / 2 - amp);
      ctx.lineTo(x, h / 2 + amp);
      ctx.stroke();
    }
  }
  ruler() {
    const { ctx, w, h } = canvas('ruler');
    let unit =
      [0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600].find(
        (x) => x * this.scale >= 95,
      ) || 7200;
    const n = unit * this.scale > 160 ? 10 : 5,
      minor = unit / n;
    ctx.font = '12px "SFMono-Regular", Consolas, monospace';
    ctx.fillStyle = '#5d5d5d';
    for (let i = Math.ceil(this.offset / minor - 0.001); i * minor <= this.offset + this.span + 0.0001; i++) {
      const x = Math.round((i * minor - this.offset) * this.scale);
      ctx.fillStyle = i % n ? '#d7d7d7' : '#bebebe';
      ctx.fillRect(x, h - (i % n ? 5 : 9), 1, i % n ? 5 : 9);
      if (i % n === 0) {
        const label = stamp(i * minor, unit < 0.1 || unit === 0.25 ? 2 : unit < 1 ? 1 : 0);
        const width = ctx.measureText(label).width;
        if ((x >= width / 2 || i === 0) && x + width / 2 <= w) {
          ctx.fillStyle = '#616161';
          ctx.fillText(label, Math.max(0, x - width / 2), 26);
        }
      }
    }
  }
  render() {
    if (!this.p || !this.width) return;
    const scrollWidth = $('track').clientWidth;
    const fraction = Math.min(1, this.span / this.p.duration);
    const thumb = Math.max(22, scrollWidth * fraction);
    this.offset = clamp(this.offset, 0, this.maxOffset);
    const progress = this.maxOffset ? this.offset / this.maxOffset : 0;
    $('track').setAttribute('aria-valuenow', Math.round(progress * 100));
    $('thumb').style.cssText = 'left:' + progress * (scrollWidth - thumb) + 'px;width:' + thumb + 'px';
    const zoom = this.maxZoom === 1 ? 0 : (Math.log(1 / fraction) / Math.log(this.maxZoom)) * 100;
    $('zoom').value = zoom;
    $('zoom').style.setProperty('--fill', zoom + '%');
    $('plus').disabled = zoom >= 99.99 || this.maxZoom === 1;
    $('minus').disabled = zoom <= 0.01;
    this.ruler();
    this.drawWords();
    this.cursor();
  }
  drawWords() {
    this.wave();
    const words = this.words,
      scale = this.scale;
    const x = (t) => (t - this.offset) * scale;
    let labels = '',
      handles = '';
    const start = x(this.start),
      end = x(this.end);
    $('region').style.cssText = 'left:' + start + 'px;width:' + (end - start) + 'px';
    for (let i = nearest(words, this.offset); i < words.length; i++) {
      const w = words[i],
        left = x(w.start),
        right = x(w.end);
      if (left > this.width) break;
      const width = Math.max(1, right - left - 2);
      if (width < 2 && this.span > 20) continue;
      const selected = i >= this.from && i <= this.to;
      const cls = 'clip' + (selected ? ' active' : '') + (width < 16 ? ' micro' : width < 47 ? ' tiny' : '');
      const info = escape(w.text) + ' · ' + stamp(w.start) + ' – ' + stamp(w.end);
      labels +=
        '<button tabindex="-1" class="' +
        cls +
        '" data-idx="' +
        i +
        '" style="left:' +
        (left + 1) +
        'px;width:' +
        width +
        'px" title="' +
        info +
        '" aria-label="' +
        info +
        '">' +
        escape(w.text) +
        '</button>';
    }
    for (const [edge, left, time] of [
      ['start', start, this.start],
      ['end', end, this.end],
    ]) {
      const offset = end - start < 14 ? (edge === 'start' ? -6 : 6) : 0;
      handles +=
        '<button class="boundary" data-edge="' +
        edge +
        '" style="left:' +
        (left + offset) +
        'px" aria-label="Edit ' +
        edge +
        ' time, ' +
        stamp(time) +
        '" title="Drag ' +
        edge +
        ' · ' +
        stamp(time) +
        '"><b></b></button>';
    }
    $('labels').innerHTML = labels;
    $('handles').innerHTML = handles;
    for (const node of $('handles').children)
      node.onclick = (e) => {
        if (!e.detail) this.onEdit();
      };
  }
  renderSelection(scrollText = true) {
    this.drawWords();
    this.cursor();
    this.onSelect(this.from, this.to, scrollText);
  }
  cursor() {
    const x = (this.pos - this.offset) * this.scale;
    $('playhead').style.left = x + 'px';
    $('elapsed').textContent = stamp(this.pos);
  }
  scroll(offset) {
    this.offset = offset;
    this.render();
  }
  reveal(t) {
    if (t < this.offset + 0.01 || t > this.offset + this.span - 0.01) this.scroll(t - this.span * 0.32);
  }
  zoom(delta) {
    const z = clamp(+$('zoom').value + delta, 0, 100);
    const at = clamp((this.pos - this.offset) / this.span, 0, 1);
    const ratio = at === 0 || at === 1 ? 0.5 : at;
    const center = this.offset + ratio * this.span;
    this.span = this.p.duration / Math.pow(this.maxZoom, z / 100);
    this.scroll(center - ratio * this.span);
  }
  scrub(e) {
    e.preventDefault();
    const bar = $('track'),
      rail = bar.getBoundingClientRect(),
      thumb = $('thumb').getBoundingClientRect();
    const d = e.target.id === 'thumb' ? e.clientX - thumb.left : thumb.width / 2;
    if (thumb.width >= rail.width) return;
    const move = (ev) =>
      this.scroll(this.maxOffset * ((ev.clientX - rail.left - d) / (rail.width - thumb.width)));
    move(e);
    bar.setPointerCapture(e.pointerId);
    bar.onpointermove = move;
    bar.onlostpointercapture = () => (bar.onpointermove = null);
  }
  down(e) {
    if (e.button !== 0 || !this.p || !e.isPrimary) return;
    const el = $('timeline'),
      rect = el.getBoundingClientRect(),
      scale = this.scale;
    const x = e.clientX - rect.left,
      t = clamp(this.offset + x / scale, 0, this.p.duration);
    const edge = e.target.closest('[data-edge]')?.dataset.edge;
    const hit = e.target.closest('[data-idx]');
    if (!edge && !hit && e.target.id !== 'region') {
      this.select(nearest(this.words, t), e.shiftKey, t);
      return;
    }
    const i = hit ? +hit.dataset.idx : this.from;
    if (e.shiftKey && hit) {
      this.select(i, true);
      return;
    }
    e.preventDefault();
    this.pause();
    if (!edge && this.lastHit === i && performance.now() - this.lastClick < 340 && e.clientX === this.lastX) {
      this.lastClick = 0;
      this.onEdit();
      return;
    }
    if (hit && (i < this.from || i > this.to)) this.select(i, false, null, false);
    const old = this.words,
      action = edge || 'move';
    el.setPointerCapture(e.pointerId);
    let moved = false;
    const bubble = document.createElement('span');
    bubble.id = 'bubble';
    el.onpointermove = (ev) => {
      if (!moved && Math.abs(ev.clientX - e.clientX) < 3) return;
      if (!moved) {
        el.append(bubble);
        el.classList.add(edge ? 'trimming' : 'dragging');
      }
      moved = true;
      this.p.words = adjust(
        old,
        this.from,
        this.to,
        action,
        (ev.clientX - e.clientX) / scale,
        this.p.duration,
      );
      this.pos = edge === 'end' ? this.end : this.start;
      bubble.textContent = stamp(this.pos);
      bubble.style.left = clamp((this.pos - this.offset) * scale, 45, rect.width - 45) + 'px';
      this.drawWords();
      this.cursor();
    };
    const release = (ev) => {
      el.onpointermove = el.onpointerup = el.onpointercancel = el.onlostpointercapture = null;
      el.classList.remove('trimming', 'dragging');
      bubble.remove();
      if (!this.p) return;
      if (ev.type !== 'pointerup') {
        this.p.words = old;
        this.render();
        return;
      }
      if (moved) {
        this.seek(this.start);
        if (old[this.from].start !== this.start || old[this.to].end !== this.end) this.onChange(old);
      } else {
        this.lastClick = performance.now();
        this.lastHit = i;
        this.lastX = e.clientX;
        if (edge) {
          this.onEdit();
          return;
        }
        if (hit) this.select(i);
        else this.seek(t);
      }
    };
    el.onpointerup = el.onpointercancel = el.onlostpointercapture = release;
  }
  seek(t) {
    this.pos = t;
    this.audio.currentTime = t;
    this.cursor();
  }
  select(i, extend = false, t = null, reveal = true) {
    this.pause();
    if (!extend) this.anchor = i;
    this.from = Math.min(this.anchor, i);
    this.to = Math.max(this.anchor, i);
    const time = t ?? this.words[i].start;
    this.seek(time);
    if (reveal) {
      const w = this.words[i];
      if (w.start < this.offset + 0.015 || w.end > this.offset + this.span - 0.015)
        this.scroll(time - this.span * 0.35);
    }
    this.renderSelection();
  }
  step(n, extend = false) {
    const index = this.audio.paused
      ? extend
        ? this.anchor === this.from
          ? this.to
          : this.from
        : n > 0
          ? this.to
          : this.from
      : nearest(this.words, this.pos);
    this.select(clamp(index + n, 0, this.words.length - 1), extend);
  }
  pause() {
    this.audio.pause();
    cancelAnimationFrame(this.frame);
    this.until = null;
    this.previewRequest?.abort();
    this.previewRequest = null;
    if (this.snippet) {
      this.snippet.onended = null;
      this.snippet.stop();
      this.snippet.disconnect();
      this.snippet = null;
      this.playIcon(false);
      this.onPlaying(-1);
    }
  }
  playIcon(playing) {
    const word = playing ? 'Pause' : 'Play';
    $('play').innerHTML = icon(word);
    $('play').setAttribute('aria-label', word);
    $('play').title = word + ' (Space)';
  }
  async preview(start = this.start, end = this.end) {
    this.pause();
    this.seek(start);
    // For short selections, schedule only the chosen PCM samples. A timer
    // stopping ordinary playback can include the beginning of the next word.
    if (end - start <= 60 && window.AudioContext && this.audio.playbackRate === 1) {
      const controller = new AbortController();
      this.previewRequest = controller;
      try {
        this.context ??= new AudioContext();
        await this.context.resume();
        const first = Math.round(start * 16000),
          last = Math.round(end * 16000);
        const response = await fetch(this.audio.src, {
          headers: { Range: 'bytes=' + (44 + first * 2) + '-' + (43 + last * 2) },
          signal: controller.signal,
        });
        if (response.status !== 206) throw Error();
        const pcm = new Int16Array(await response.arrayBuffer());
        if (controller.signal.aborted) return;
        const buffer = this.context.createBuffer(1, pcm.length, 16000);
        const channel = buffer.getChannelData(0);
        for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768;
        const source = this.context.createBufferSource();
        source.buffer = buffer;
        source.connect(this.context.destination);
        this.snippet = source;
        this.playIcon(true);
        source.onended = () => {
          this.pause();
          this.seek(this.start);
        };
        const time = this.context.currentTime;
        source.start();
        const animate = () => {
          if (this.snippet !== source) return;
          this.pos = Math.min(end, start + this.context.currentTime - time);
          this.cursor();
          this.onPlaying(nearest(this.words, this.pos));
          this.frame = requestAnimationFrame(animate);
        };
        animate();
        return;
      } catch (e) {
        if (controller.signal.aborted) return;
      }
    }
    this.until = end;
    await this.play();
  }
  async toggle(preview = false) {
    if (this.previewRequest || !this.audio.paused) {
      this.pause();
      return;
    }
    if (preview) return this.preview();
    await this.play();
  }
  async play() {
    if (this.pos >= this.p.duration - 0.001) this.seek(0);
    this.audio.currentTime = this.pos;
    try {
      await this.audio.play();
    } catch (e) {
      if (e.name !== 'AbortError') toast('Audio unavailable. Reopen the file and try again.');
    }
  }
  tick() {
    if (!this.p || this.audio.paused) return;
    this.pos = this.audio.currentTime;
    if (this.until && this.pos >= this.until) {
      this.pause();
      this.seek(this.start);
      return;
    }
    if (this.pos > this.offset + this.span || this.pos < this.offset) this.scroll(this.pos - this.span * 0.1);
    const i = nearest(this.words, this.pos),
      w = this.words[i];
    if (this.from === this.to && this.from !== i && !this.until) {
      this.from = this.to = this.anchor = i;
      this.renderSelection(false);
    }
    this.onPlaying(this.pos >= w.start && this.pos < w.end ? i : -1);
    this.cursor();
    this.frame = requestAnimationFrame(() => this.tick());
  }
}
