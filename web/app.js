import { desktop, nativeAction, connectDesktop } from './desktop.js';
import { $, icon, escape, ms, stamp, active, request, toast } from './common.js';
import { Timeline } from './timeline.js';
import { adjust } from './timing.js';
import { modal, show, submit, close, problem, pending } from './dialog.js';
import { importFiles, languageOptions } from './import.js';

for (const i of document.querySelectorAll('[data-icon]')) i.outerHTML = icon(i.dataset.icon, i.className);
const local = {
  get(key) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch {}
  },
};
let project = null,
  entries = [],
  undo = [],
  redo = [],
  dirty = false,
  saving = null,
  sequence = 0;
let pollTimer,
  libraryRefresh,
  playing = -1,
  nodes = [],
  matches = [],
  matchIndex = -1;
const timeline = new Timeline({
  onSelect: highlight,
  onPlaying: playingWord,
  onChange: (old) => commit(old),
  onEdit: editSelection,
});
const guarded =
  (fn) =>
  async (...args) => {
    try {
      await fn(...args);
    } catch (e) {
      problem(e.message);
    }
  };
const busy = () => entries.some(active);
const editable = () => !!project?.words.length && !active(project);

function savedState(error) {
  $('saved').innerHTML = error
    ? '<button class="retry">Retry save</button>'
    : dirty || saving
      ? 'Saving…'
      : icon('Check') + 'Saved to Library';
  if (error) {
    $('saved').querySelector('button').onclick = guarded(flush);
    toast(error.message);
  }
}
async function flush() {
  if (saving) return saving;
  if (!project || !dirty) return;
  const p = project;
  saving = (async () => {
    while (dirty) {
      dirty = false;
      const result = await request('projects/' + p.id, {
        revision: p.revision,
        words: p.words,
        transcript: p.transcript,
      });
      p.revision = result.revision;
      Object.assign(entries.find((row) => row.id === p.id) || {}, {
        revision: p.revision,
        count: p.words.length,
      });
    }
  })();
  savedState();
  try {
    await saving;
  } catch (err) {
    dirty = true;
    savedState(err);
    throw err;
  } finally {
    saving = null;
    if (!dirty) savedState();
  }
}
function snapshot(words = project.words, transcript = project.transcript) {
  return { words, transcript, from: timeline.from, to: timeline.to };
}
function commit(words, transcript = project.transcript) {
  undo.push(snapshot(words, transcript));
  if (undo.length > 80) undo.shift();
  redo = [];
  changed();
}
function changed() {
  dirty = true;
  buildText();
  timeline.renderSelection(false);
  historyButtons();
  flush().catch(() => {});
}
function historyButtons() {
  $('undo').disabled = !undo.length;
  $('redo').disabled = !redo.length;
}
function restore(src, dst) {
  if (!src.length || !editable()) return;
  timeline.pause();
  dst.push(snapshot());
  const state = src.pop();
  project.words = state.words;
  project.transcript = state.transcript;
  timeline.anchor = timeline.from = state.from;
  timeline.to = state.to;
  timeline.seek(timeline.start);
  timeline.reveal(timeline.start);
  changed();
  highlight(timeline.from, timeline.to, true);
}

function buildText() {
  const words = project.words;
  $('words-count').textContent = words.length + (words.length === 1 ? ' word' : ' words');
  let start = 0,
    html = '',
    line = '',
    letters = 0;
  const compact = ['ja', 'zh'].includes(project.language);
  for (let i = 0; i < words.length; i++) {
    const w = words[i],
      next = words[i + 1];
    letters += w.text.length + 1;
    line +=
      (line && !compact ? ' ' : '') +
      '<span class="word" data-word="' +
      i +
      '" title="' +
      stamp(w.start) +
      ' – ' +
      stamp(w.end) +
      ' · Double-click to edit">' +
      escape(w.text) +
      '</span>';
    const sentence = /[.?!。？！]["’”]*$/.test(w.text),
      clause = /[,，:、]$/.test(w.text);
    if (
      !next ||
      next.start - w.end > 0.75 ||
      (sentence && letters > 36) ||
      letters >= 145 ||
      (letters > 84 && clause) ||
      w.end - words[start].start > 10
    ) {
      const t = stamp(words[start].start, 0);
      html +=
        '<div class="para"><button class="stamp" data-start="' +
        start +
        '" title="Play from ' +
        t +
        '">' +
        t +
        '</button><p dir="auto">' +
        line +
        '</p></div>';
      line = '';
      letters = 0;
      start = i + 1;
    }
  }
  $('text').innerHTML = html;
  nodes = [...$('text').querySelectorAll('[data-word]')];
  if (!$('find').hidden) search(false);
}
function revealText(i) {
  const el = nodes[i],
    box = $('text'),
    visible = box.getBoundingClientRect();
  if (!el || box.scrollHeight <= box.clientHeight) return;
  const r = el.getBoundingClientRect();
  if (r.top < visible.top + 5 || r.bottom > visible.bottom - 5)
    box.scrollTop += r.top - visible.top - box.clientHeight * 0.38;
}
function highlight(a, b, scroll) {
  $('words-count').hidden = a !== b;
  if (timeline.audio.paused) {
    const w = project.words;
    $('selection').textContent =
      (a === b ? w[a].text : b - a + 1 + ' words') + ', ' + stamp(w[a].start) + ' to ' + stamp(w[b].end);
  }
  const range = $('range-edit');
  range.hidden = a === b;
  if (a !== b) range.innerHTML = icon('MoveHorizontal') + 'Shift ' + (b - a + 1) + ' words';
  $('text')
    .querySelectorAll('.chosen,.current')
    .forEach((el) => el.classList.remove('chosen', 'current'));
  for (let i = a; i <= b; i++) nodes[i]?.classList.add('chosen');
  nodes[a]?.closest('.para').classList.add('current');
  if (scroll) revealText(timeline.anchor === a ? b : a);
}
function playingWord(i) {
  if (playing === i) return;
  nodes[playing]?.classList.remove('sounding');
  playing = i;
  if (i >= 0) {
    nodes[i]?.classList.add('sounding');
    revealText(i);
  }
}
$('range-edit').onclick = editSelection;
let draggingText = false;
$('text').onpointerdown = (e) => {
  const idx = e.target.dataset.word;
  draggingText = false;
  if (idx == null || e.button !== 0 || e.shiftKey || e.pointerType === 'touch') return;
  const anchor = +idx;
  let last = anchor;
  const area = $('text');
  // Don't capture taps. Once a new word is reached the whole range can move.
  area.onpointermove = (ev) => {
    if (!ev.buttons) return;
    const target = document.elementFromPoint(ev.clientX, ev.clientY)?.closest('[data-word]');
    if (!target || +target.dataset.word === last) return;
    last = +target.dataset.word;
    if (!draggingText) {
      draggingText = true;
      area.setPointerCapture(e.pointerId);
      timeline.anchor = anchor;
    }
    timeline.select(last, true);
  };
  const release = () => {
    area.onpointermove = area.onpointercancel = area.onlostpointercapture = null;
    if (draggingText) {
      timeline.seek(timeline.start);
      timeline.reveal(timeline.start);
    }
  };
  window.addEventListener('pointerup', release, { once: true });
  area.onpointercancel = area.onlostpointercapture = release;
};
$('text').onclick = (e) => {
  if (draggingText) {
    draggingText = false;
    return;
  }
  const { word, start } = e.target.dataset;
  if (start != null) {
    timeline.select(+start);
    timeline.toggle();
  }
  if (word != null) timeline.select(+word, e.shiftKey);
};
$('text').ondblclick = (e) => {
  if (e.target.dataset.word != null) editSelection();
};
function findNext(n) {
  if (!matches.length) return;
  matchIndex = (matchIndex + n + matches.length) % matches.length;
  timeline.select(matches[matchIndex]);
  $('matches').textContent = matchIndex + 1 + ' / ' + matches.length;
}
function search(move = true) {
  const q = $('query').value.trim().toLocaleLowerCase();
  matches = [];
  matchIndex = -1;
  nodes.forEach((node, i) => {
    const hit = !!q && node.textContent.toLocaleLowerCase().includes(q);
    node.classList.toggle('hit', hit);
    if (hit) matches.push(i);
  });
  $('matches').textContent = q ? String(matches.length) : '';
  if (move) findNext(1);
}
function toggleSearch(open) {
  $('find').hidden = !open;
  if (open) {
    $('query').focus();
    $('query').select();
  } else {
    $('query').value = '';
    search(false);
  }
}
$('search').onclick = () => toggleSearch($('find').hidden);
$('close-find').onclick = () => toggleSearch(false);
$('query').oninput = () => search();
$('forward').onclick = () => findNext(1);
$('back').onclick = () => findNext(-1);
$('query').onkeydown = (e) => {
  if (e.key === 'Enter') findNext(e.shiftKey ? -1 : 1);
  if (e.key === 'Escape') toggleSearch(false);
};

function status() {
  const el = $('message'),
    p = project;
  el.hidden = true;
  el.className = '';
  if (!p) return;
  if (active(p)) {
    const summary = entries.find((row) => row.id === p.id);
    const msg = summary?.progress || 'Waiting to align…';
    el.className = 'busy';
    if (!el.querySelector('#stop')) {
      el.innerHTML =
        icon('LoaderCircle', 'spin') + '<div></div><button class="btn plain" id="stop">Cancel</button>';
      $('stop').onclick = guarded(() => command('cancel'));
    }
    el.querySelector('div').textContent = msg;
  } else if (p.error || p.warning || p.unaligned?.length) {
    let msg = p.error || p.warning;
    if (p.unaligned?.length) msg += ' Untimed words (' + p.unaligned.length + ') — ' + p.unaligned.join(' ');
    el.innerHTML =
      icon('TriangleAlert') +
      '<div>' +
      escape(msg) +
      '</div><button class="btn plain" id="retry">Review transcript</button>';
    $('retry').onclick = editTranscript;
  } else return;
  el.hidden = false;
}

async function refresh() {
  entries = await request('projects');
  $('count').textContent = entries.length;
  $('count').classList.toggle('processing', busy());
  $('library').title = busy() ? entries.filter(active).length + ' in queue' : 'Open library';
  if (modal.open && modal.classList.contains('library-modal')) libraryRefresh?.();
  clearTimeout(pollTimer);
  if (busy()) pollTimer = setTimeout(poll, 900);
}
async function poll() {
  try {
    await refresh();
    if (!active(project)) return;
    const row = entries.find((p) => p.id === project.id);
    if (!active(row)) await openProject(row?.id || entries[0]?.id);
    else status();
  } catch {
    pollTimer = setTimeout(poll, 2500);
  }
}
async function openProject(id) {
  const ticket = ++sequence;
  await flush();
  const p = id ? await request('projects/' + id) : null;
  if (ticket !== sequence) return;
  timeline.reset();
  playing = -1;
  undo = [];
  redo = [];
  historyButtons();
  project = p;
  $('empty').hidden = !!p;
  $('doc').hidden = !p;
  $('editor').hidden = !editable();
  $('export').disabled = $('export-options').disabled = !p || active(p);
  $('options').disabled = active(p);
  $('doc-menu').hidden = true;
  $('message').innerHTML = '';
  if (!p) {
    document.title = 'Cadence';
    return;
  }
  local.set('current', id);
  $('title').textContent = p.name;
  document.title = p.name + ' · Cadence';
  $('sample').hidden = !p.sample;
  savedState();
  status();
  if (editable()) {
    toggleSearch(false);
    buildText();
    $('text').scrollTop = 0;
    timeline.open(p);
  }
}
export async function imported(ids) {
  if (!ids.length) return;
  await refresh();
  await openProject(ids[0]);
  if (ids.length > 1) openLibrary();
}
async function command(action, data = {}) {
  await flush();
  const result = await request('projects/' + project.id, { revision: project.revision, action, ...data });
  await refresh();
  if (action === 'save') {
    project.revision = result.revision;
    project.name = result.name;
    $('title').textContent = result.name;
    document.title = result.name + ' · Cadence';
  } else await openProject(result.id || entries[0]?.id);
}
function rename() {
  submit(
    'Rename file',
    '<label class="field">Name<input id="rename" maxlength="160" autofocus></label>',
    'Save',
    async () => {
      const name = $('rename').value.trim();
      if (!name) throw Error('Give this file a name.');
      await command('save', { name });
    },
    'primary',
    'compact',
  );
  $('rename').value = project.name;
  $('rename').select();
}
function removeFiles(ids) {
  const name =
    ids.length === 1 ? '“' + escape(entries.find((x) => x.id === ids[0]).name) + '”' : ids.length + ' files';
  const back = modal.classList.contains('library-modal') && modal.open;
  submit(
    'Delete ' + (ids.length === 1 ? 'file?' : 'files?'),
    '<p>This will permanently remove ' +
      name +
      ' and its audio from Cadence. Your original files will stay on your computer.</p>',
    'Delete',
    async () => {
      await flush();
      const reload = ids.includes(project?.id);
      for (const id of ids) {
        const row = entries.find((e) => e.id === id);
        await request('projects/' + id, { revision: row.revision, action: 'delete' });
      }
      await refresh();
      if (reload) await openProject(entries[0]?.id);
      if (back && entries.length) openLibrary();
    },
    'destructive',
    'compact',
  );
}
function editTranscript() {
  timeline.pause();
  const spec = project.draft || project;
  submit(
    'Edit transcript',
    '<label class="field">Transcript<textarea id="transcript" rows="9" dir="auto" autofocus></textarea></label>' +
      '<label class="field">Language<select id="language">' +
      languageOptions(spec.language) +
      '</select></label>' +
      '<p class="subtle">' +
      (project.words.length
        ? 'Aligning again replaces your timing edits when it succeeds.'
        : 'Use the exact words spoken, including repetitions.') +
      '</p>',
    'Align words',
    async () => {
      const transcript = $('transcript').value.trim();
      if (!transcript) throw Error('Enter a transcript.');
      await command('align', { transcript, language: $('language').value });
    },
  );
  $('transcript').value = spec.transcript;
}
function replaceText(words, i, value) {
  // Keep the original whitespace, punctuation and any unaligned text.
  let cursor = 0;
  for (let k = 0; k <= i; k++) {
    const pos = project.transcript.indexOf(words[k].text, cursor);
    if (pos < 0) throw Error('Edit the full transcript to change this word.');
    cursor = pos + words[k].text.length;
    if (k === i) return project.transcript.slice(0, pos) + value + project.transcript.slice(cursor);
  }
}
function editSelection() {
  if (!editable()) return;
  timeline.pause();
  const { from: a, to: b, start, end, words } = timeline;
  const one = a === b;
  const fields = one
    ? '<label class="field">Word<input id="word" dir="auto" autofocus></label>'
    : '<p>' +
      escape(words[a].text) +
      ' … ' +
      escape(words[b].text) +
      '</p><label class="field">Shift all selected words (seconds)<input id="shift" type="number" step="0.01" value="0" autofocus></label>';
  const times =
    '<div class="field-row"><label class="field">Start (seconds)<input type="number" id="start" step="0.001" value="' +
    start.toFixed(3) +
    '"></label>' +
    '<label class="field">End (seconds)<input type="number" id="end" step="0.001" value="' +
    end.toFixed(3) +
    '"></label></div>';
  submit(
    one ? 'Edit word' : 'Edit ' + (b - a + 1) + ' words',
    fields + (one ? times : ''),
    'Save',
    async () => {
      let out,
        transcript = project.transcript;
      if (one) {
        const value = $('word').value.trim(),
          left = ms($('start').valueAsNumber),
          right = ms($('end').valueAsNumber);
        if (!value || /\s/u.test(value))
          throw Error('Enter one word, or use Edit text to change the full transcript.');
        if (!(left >= 0 && right > left && right <= project.duration))
          throw Error('Choose a valid start and end within the audio.');
        out = words;
        for (const edge of left >= end ? ['end', 'start'] : ['start', 'end'])
          out = adjust(out, a, b, edge, edge === 'start' ? left - start : right - end, project.duration);
        if (out[a].start !== left || out[b].end !== right)
          throw Error('Leave at least 0.01 seconds for each neighboring word.');
        if (value !== words[a].text) transcript = replaceText(words, a, value);
        out[a] = { ...out[a], text: value };
      } else {
        const delta = ms($('shift').valueAsNumber);
        if (!Number.isFinite(delta)) throw Error('Enter a shift in seconds.');
        out = adjust(words, a, b, 'move', delta, project.duration);
        if (ms(out[a].start - start) !== delta)
          throw Error('That would overlap other words or leave the audio. Choose a smaller shift.');
      }
      const old = project.transcript;
      project.words = out;
      project.transcript = transcript;
      timeline.seek(timeline.start);
      timeline.reveal(timeline.start);
      commit(words, old);
    },
    'primary',
    'compact',
  );
  if (one) {
    $('word').value = words[a].text;
    $('word').select();
  }
  const preview = document.createElement('button');
  preview.className = 'btn plain';
  preview.style.marginRight = 'auto';
  preview.innerHTML = icon('Play') + 'Listen';
  preview.onclick = () => {
    const delta = one ? 0 : $('shift').valueAsNumber;
    const left = one ? $('start').valueAsNumber : start + delta;
    const right = one ? $('end').valueAsNumber : end + delta;
    if (!(left >= 0 && right > left && right <= project.duration)) {
      problem('Choose a valid start and end within the recording.');
      return;
    }
    problem('');
    timeline.preview(left, right);
  };
  modal.addEventListener('close', () => timeline.pause(), { once: true });
  $('cancel').before(preview);
}

const actions = [
  ['Pencil', 'Rename', rename],
  ['Copy', 'Duplicate', guarded(() => command('duplicate'))],
  ['RotateCw', 'Re-align', editTranscript],
  ['Trash2', 'Delete', () => removeFiles([project.id])],
];
$('doc-menu').innerHTML = actions
  .map(
    ([ic, label], i) =>
      '<button class="btn plain ' + (i === 3 ? 'danger' : '') + '">' + icon(ic) + label + '</button>',
  )
  .join('');
[...$('doc-menu').children].forEach(
  (el, i) =>
    (el.onclick = () => {
      $('doc-menu').hidden = true;
      actions[i][2]();
    }),
);
$('options').onclick = () => {
  const menu = $('doc-menu');
  menu.hidden = !menu.hidden;
  const r = menu.getBoundingClientRect();
  if (r.right > innerWidth - 10) {
    menu.style.left = 'auto';
    menu.style.right = '0';
  }
  if (!menu.hidden) menu.firstElementChild.focus();
};
document.addEventListener('pointerdown', (e) => {
  if (!e.target.closest('.anchor')) $('doc-menu').hidden = true;
});
$('edit').onclick = editTranscript;
$('redo').onclick = () => restore(redo, undo);
$('undo').onclick = () => restore(undo, redo);

function openLibrary() {
  timeline.pause();
  const selected = new Set();
  const savedAt = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  show(
    'Library',
    '<input id="filter" type="search" placeholder="Search files" aria-label="Search files"><div id="entries" class="entries"></div>',
    '<label class="row"><input id="all" type="checkbox">Select all</label><div class="spacer"></div>' +
      '<button id="remove" class="icon danger" aria-label="Delete selected" title="Delete selected">' +
      icon('Trash2') +
      '</button>' +
      '<button id="bulk" class="btn primary">' +
      icon('Download') +
      'Export</button>',
    'library-modal',
  );
  modal.querySelector('.dialog-actions').classList.add('library-actions');
  const filtered = () =>
    entries.filter((e) => e.name.toLocaleLowerCase().includes($('filter').value.trim().toLocaleLowerCase()));
  function selectedState() {
    const rows = filtered();
    $('bulk').disabled = !selected.size || entries.some((p) => active(p) && selected.has(p.id));
    $('bulk').innerHTML = icon('Download') + 'Export' + (selected.size ? ' (' + selected.size + ')' : '');
    $('remove').disabled = !selected.size || entries.some((p) => active(p) && selected.has(p.id));
    $('all').checked = rows.length > 0 && rows.every((p) => selected.has(p.id));
    $('all').indeterminate = !$('all').checked && rows.some((p) => selected.has(p.id));
  }
  libraryRefresh = () => {
    const rows = filtered();
    const focus = document.activeElement?.closest('.entry')?.dataset.id;
    const tag = document.activeElement?.localName;
    $('entries').innerHTML =
      rows
        .map((p) => {
          const info = active(p)
            ? p.progress || 'Queued'
            : p.error
              ? 'Needs attention'
              : stamp(p.duration, 0) + ' · ' + p.count + ' words · ' + savedAt.format(p.updated * 1000);
          return (
            '<div class="entry' +
            (p.id === project?.id ? ' open' : '') +
            '" data-id="' +
            p.id +
            '">' +
            '<input aria-label="Select ' +
            escape(p.name) +
            '" type="checkbox" ' +
            (selected.has(p.id) ? 'checked' : '') +
            '>' +
            '<button><span class="file-icon">' +
            (active(p) ? icon('LoaderCircle', 'spin') : icon('AudioLines')) +
            '</span>' +
            '<span class="file-label"><strong>' +
            escape(p.name) +
            '</strong><small>' +
            escape(info) +
            '</small></span>' +
            '<span class="spacer"></span>' +
            icon('ChevronRight', 'sm') +
            '</button></div>'
          );
        })
        .join('') || '<p class="subtle" style="padding:12px">No matching files.</p>';
    if (focus)
      $('entries')
        .querySelector('[data-id="' + focus + '"] ' + tag)
        ?.focus({ preventScroll: true });
    selectedState();
  };
  $('filter').oninput = libraryRefresh;
  $('entries').onchange = (e) => {
    const id = e.target.closest('.entry').dataset.id;
    if (e.target.checked) selected.add(id);
    else selected.delete(id);
    selectedState();
  };
  $('entries').onclick = guarded(async (e) => {
    if (!e.target.closest('button')) return;
    await openProject(e.target.closest('.entry').dataset.id);
    close();
  });
  $('all').onchange = (e) => {
    for (const p of filtered()) e.target.checked ? selected.add(p.id) : selected.delete(p.id);
    libraryRefresh();
  };
  $('remove').onclick = () => removeFiles([...selected]);
  $('bulk').onclick = () => exportFiles([...selected]);
  libraryRefresh();
}

async function downloadFiles(ids, format, grouped = false) {
  await flush();
  const data = { ids, format, grouped };
  if (ids.length === 1 && ids[0] === project?.id) data.revision = project.revision;
  if (desktop) {
    const name = ids.length > 1 ? 'Cadence exports' : entries.find((p) => p.id === ids[0])?.name || 'Project';
    const result = await nativeAction('save', { ...data, name });
    if (result.error) throw Error(result.error);
    return result.ok;
  }
  const result = await request('export', data);
  let blob;
  try {
    blob = await result.blob();
    if (!blob.size || blob.size !== Number(result.headers.get('Content-Length'))) throw Error();
  } catch {
    throw Error('The download was interrupted. Check that Cadence is running and try again.');
  }
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = decodeURIComponent(result.headers.get('Content-Disposition').split("''")[1]);
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  return true;
}

function exportFiles(ids) {
  timeline.pause();
  const rows = ids.map((id) => entries.find((p) => p.id === id));
  const types = {
    csv: 'CSV · Word timings',
    json: 'JSON · Words and transcript',
    srt: 'SRT · Subtitles',
    vtt: 'WebVTT · Subtitles',
    txt: 'TXT · Transcript',
    cadence: '.cadence · Audio and edits',
  };
  const ready = rows.every((p) => p.count > 0);
  const current = ready && ids.length === 1 ? local.get('format') || 'csv' : 'cadence';
  const options = Object.entries(types)
    .filter(([key]) => ready || ['json', 'txt', 'cadence'].includes(key))
    .map(
      ([key, label]) =>
        '<option value="' + key + '" ' + (key === current ? 'selected' : '') + '>' + label + '</option>',
    )
    .join('');
  const warn = rows.some((p) => p.warning)
    ? '<p class="subtle">Only timed words appear in timing and subtitle exports. JSON also includes the full transcript.</p>'
    : '';
  submit(
    ids.length === 1 ? 'Export file' : 'Export ' + ids.length + ' files',
    '<label class="field">Format<select id="format">' +
      options +
      '</select></label>' +
      '<label class="field" id="cues" hidden>Subtitles<select id="grouping"><option value="word">One word at a time</option><option value="line">Group into lines</option></select></label>' +
      warn,
    icon('Download') + (desktop ? 'Save' : 'Download') + (ids.length > 1 ? ' ZIP' : ''),
    async () => {
      const format = $('format').value;
      await downloadFiles(ids, format, $('grouping').value === 'line');
      if (ids.length === 1) local.set('format', format);
    },
    'primary',
    'compact',
  );
  $('format').onchange = () => ($('cues').hidden = !['srt', 'vtt'].includes($('format').value));
  $('format').onchange();
}
$('export').onclick = guarded(async () => {
  const current = project;
  $('export').disabled = true;
  try {
    if (await downloadFiles([current.id], 'cadence')) {
      toast(desktop ? 'Project saved. Later edits save to Library.' :
        'Downloading your .cadence copy. Later edits save to Library.');
    }
  } finally {
    if (project === current) $('export').disabled = active(project);
  }
});
$('export-options').onclick = () => exportFiles([project.id]);
function opened(result) {
  if (modal.open) {
    modal.addEventListener('close', () => opened(result), { once: true });
    return;
  }
  return guarded(async () => {
    if (result.ids?.length) await imported(result.ids);
    if (result.error) problem(result.error);
  })();
}
$('open-project').onclick = guarded(async () => {
  timeline.pause();
  if (!desktop) return $('project-picker').click();
  await flush();
  await opened(await nativeAction('open'));
});
$('project-picker').onchange = (e) => {
  const files = [...e.target.files];
  e.target.value = '';
  if (files.length) importFiles(files);
};
$('library').onclick = guarded(async () => {
  await flush();
  await refresh();
  openLibrary();
});
$('import').onclick = $('empty-import').onclick = () => {
  timeline.pause();
  importFiles();
};
document.addEventListener('dragover', (e) => {
  if (modal.open || !e.dataTransfer.types.includes('Files')) return;
  e.preventDefault();
  $('drop').hidden = false;
});
document.addEventListener('dragleave', (e) => {
  if (!e.relatedTarget) $('drop').hidden = true;
});
document.addEventListener('drop', (e) => {
  $('drop').hidden = true;
  if (modal.open || !e.dataTransfer.files.length) return;
  e.preventDefault();
  timeline.pause();
  importFiles([...e.dataTransfer.files]);
});

function shortcuts() {
  const combos = [
    ['Play or pause', 'Space'],
    ['Hear selection', 'Shift', 'Space'],
    ['Previous or next word', '←', '→'],
    ['Select a range', 'Shift', 'Click'],
    ['Extend a selection', 'Shift', '← / →'],
    ['Select all words', '⌘ / Ctrl', 'A'],
    ['Edit selection', 'Enter'],
    ['Shift by 10 ms', 'Alt', '← / →'],
    ['Zoom', '−', '+'],
    ['Find a word', '⌘ / Ctrl', 'F'],
    ['Open a .cadence file', '⌘ / Ctrl', 'O'],
    ['Save a .cadence copy', '⌘ / Ctrl', 'S'],
    ['Undo', '⌘ / Ctrl', 'Z'],
    ['Redo', '⌘ / Ctrl', 'Shift', 'Z'],
  ];
  show(
    'Keyboard shortcuts',
    combos
      .map(
        ([label, ...keys]) =>
          '<div class="shortcuts">' +
          label +
          '<span class="spacer"></span>' +
          keys.map((k) => '<kbd>' + k + '</kbd>').join('') +
          '</div>',
      )
      .join(''),
    '',
    'compact',
  );
}
$('keys').onclick = shortcuts;
document.addEventListener('keydown', (e) => {
  if (modal.open) return;
  if (e.key === 'Escape') {
    $('doc-menu').hidden = true;
    return;
  }
  if (e.target.matches('input,textarea,select')) return;
  const mod = e.ctrlKey || e.metaKey;
  const key = e.key.toLowerCase();
  if (mod && !e.shiftKey && !e.altKey && (key === 'o' || key === 's')) {
    e.preventDefault();
    if (!e.repeat) $(key === 'o' ? 'open-project' : 'export').click();
    return;
  }
  if (!editable()) return;
  if (mod && key === 'z') e.shiftKey ? restore(redo, undo) : restore(undo, redo);
  else if (mod && key === 'f') toggleSearch(true);
  else if (mod && key === 'a') {
    timeline.select(0);
    timeline.select(project.words.length - 1, true);
    timeline.seek(timeline.start);
    timeline.reveal(timeline.start);
  } else if (mod) return;
  else if (key === ' ' && !(e.target.matches('button:focus-visible') && e.target.id !== 'play'))
    timeline.toggle(e.shiftKey);
  else if (key === 'enter' && !e.target.closest('button')) editSelection();
  else if (key === 'arrowleft' || key === 'arrowright') {
    const n = key === 'arrowleft' ? -1 : 1;
    if (e.altKey) {
      timeline.pause();
      const old = project.words;
      project.words = adjust(old, timeline.from, timeline.to, 'move', n * 0.01, project.duration);
      timeline.seek(timeline.start);
      timeline.reveal(timeline.start);
      commit(old);
    } else timeline.step(n, e.shiftKey);
  } else if (['-', '+', '='].includes(key)) timeline.zoom(key === '-' ? -8 : 8);
  else return;
  e.preventDefault();
});
window.addEventListener('beforeunload', (e) => {
  if (saving || dirty) {
    e.preventDefault();
    e.returnValue = true;
  }
});
guarded(async () => {
  await refresh();
  const last = local.get('current');
  await openProject(entries.find((row) => row.id === last)?.id || entries[0]?.id);
  if (desktop) {
    $('export').title = 'Save a .cadence file with audio and edits (Ctrl / ⌘ S)';
    await connectDesktop(opened, async () => {
      await flush();
      return !dirty && !saving && !document.querySelector('#file-import[inert]');
    });
  }
})();
