import { $, escape, icon, request, toast } from './common.js';
import { close, modal, pending, problem, show } from './dialog.js';
import { imported } from './app.js';

const languages = {
  auto: 'Auto-detect',
  ar: 'Arabic',
  zh: 'Chinese (Mandarin)',
  nl: 'Dutch',
  en: 'English',
  fr: 'French',
  de: 'German',
  el: 'Greek',
  it: 'Italian',
  ja: 'Japanese',
  ko: 'Korean',
  pl: 'Polish',
  pt: 'Portuguese',
  es: 'Spanish',
  vi: 'Vietnamese',
};
export function languageOptions(code) {
  return Object.entries(languages)
    .map(
      ([key, label]) => `<option value="${key}"${key === code ? ' selected' : ''}>${escape(label)}</option>`,
    )
    .join('');
}

const audioTypes = 'wav mp3 m4a aac flac ogg opus mp4 webm aiff aif wma'.split(' ');
const textTypes = ['txt', 'srt', 'vtt'];
const accept = (types) => types.map((t) => '.' + t).join(',');

function captions(text) {
  // Keep only cue payloads, dropping identifiers, timings, settings and comments.
  const entity = {
    amp: '&',
    lt: '<',
    gt: '>',
    nbsp: ' ',
    quot: '"',
    apos: "'",
    '#39': "'",
    lrm: '',
    rlm: '',
  };
  return text
    .split(/\n[ \t]*\n+/)
    .flatMap((block) => {
      const lines = block.trim().split('\n');
      if (/^(WEBVTT|NOTE|STYLE|REGION)\b/.test(lines[0])) return [];
      const time = lines.findIndex((s) => /^\s*(?:\d+:)?\d{1,2}:\d{2}[.,]\d+\s*-->/.test(s));
      if (time < 0) return [];
      return lines
        .slice(time + 1)
        .join(' ')
        .replace(/<[^>\n]+>/g, '')
        .replace(/&(amp|lt|gt|nbsp|quot|apos|#39|lrm|rlm);/g, (_, key) => entity[key])
        .trim();
    })
    .join('\n');
}

async function readFile(file, transcriptOnly) {
  const dot = file.name.lastIndexOf('.');
  const ext = dot < 0 ? '' : file.name.slice(dot + 1).toLowerCase();
  const base = file.name.slice(0, dot).trim() || file.name;
  const key = base.normalize('NFC').toLowerCase();
  if (!file.size) throw Error('The file is empty.');
  if (textTypes.includes(ext)) {
    if (file.size > 12_000_000) throw Error('Choose a smaller transcript.');
    const bytes = new Uint8Array(await file.arrayBuffer());
    const encoding =
      bytes[0] === 255 && bytes[1] === 254
        ? 'utf-16le'
        : bytes[0] === 254 && bytes[1] === 255
          ? 'utf-16be'
          : 'utf-8';
    let text;
    try {
      text = new TextDecoder(encoding, { fatal: true }).decode(bytes).replace(/\r\n?/g, '\n');
    } catch {
      throw Error('Save the transcript as UTF-8 and try again.');
    }
    if (ext !== 'txt') text = captions(text);
    if (!text.trim()) throw Error('No transcript text found.');
    if (text.length > 3_000_000) throw Error('Choose a shorter transcript.');
    return { file, key, kind: 'text', text: text.trim() };
  }
  if (transcriptOnly) throw Error('Choose a TXT, SRT or VTT transcript.');
  if (ext !== 'cadence' && !audioTypes.includes(ext))
    throw Error('Choose audio, TXT, SRT, VTT or a .cadence project.');
  if (ext === 'cadence') {
    if (file.size > 4 * 1024 ** 3 + 65 * 1024 ** 2) throw Error('This project is too large to open.');
  } else if (file.size > 2 * 1024 ** 3) throw Error('Choose audio up to 2 GB.');
  return {
    file,
    ext,
    key,
    kind: ext === 'cadence' ? 'backup' : 'audio',
    name: [...base].slice(0, 160).join(''),
    text: '',
  };
}

const audio = (row) => row.kind === 'audio';
const missing = (row) => audio(row) && !row.text.trim();
const unpaired = (row) => row.kind === 'text';

export function importFiles(files = [], language = 'en') {
  let rows = [],
    selected;
  const ids = [];
  show(
    'Import files',
    `
    <div id="file-import" class="empty-import">
      <input type="file" id="file-picker" hidden multiple accept="${accept([...audioTypes, ...textTypes, 'cadence'])}">
      <input type="file" id="text-picker" hidden accept="${accept(textTypes)}">
      <div class="import-tools">
        <button id="pick-files" autofocus>
          <span class="import-start">
            ${icon('FileUp')}
            <strong>Drop audio and transcripts here</strong>
            <span class="subtle">For batches, give each pair matching names.</span>
            <span class="import-example">
              <span>${icon('FileAudio2', 'sm')}<span class="sr-only">Audio </span>Take 1.wav</span>
              <span aria-hidden="true">+</span>
              <span>${icon('FileText', 'sm')}<span class="sr-only">Transcript </span>Take 1.txt</span>
            </span>
            <span class="subtle">Or add audio and paste the transcript.</span>
            <span class="btn primary">Choose files</span>
          </span>
          <span class="row import-more">${icon('Plus', 'sm')}Add files</span>
        </button>
        <label class="row" id="import-language" hidden>Language<select id="batch-language">${languageOptions(language)}</select></label>
      </div>
      <div class="subtle import-formats">Audio · TXT · SRT · VTT · .cadence projects</div>
      <div id="import-rows" role="list" aria-label="Files"></div>
      <div id="import-editor" hidden>
        <div class="row"><label for="import-text">Transcript</label><div class="spacer"></div>
          <button id="attach-text">${icon('FileText', 'sm')}Attach file</button>
        </div>
        <textarea id="import-text" dir="auto" rows="5" maxlength="3000000" placeholder="Paste the words as spoken…"></textarea>
      </div>
    </div>`,
    '<button class="btn plain" id="cancel-import">Cancel</button><button class="btn primary" id="start-import" disabled>Align audio</button>',
    'import-dialog',
  );
  const form = $('file-import'),
    list = $('import-rows'),
    editor = $('import-text');
  const submit = $('start-import'),
    cancel = $('cancel-import');
  const picker = $('file-picker'),
    attach = $('text-picker');

  function pair(track, transcript) {
    track.text = transcript.text;
    track.source = transcript.file.name;
    rows = rows.filter((row) => row !== transcript);
  }

  function updateButton() {
    const count = rows.length - rows.filter(unpaired).length,
      tracks = rows.filter(audio).length;
    const action = !tracks ? 'Open' : tracks === count ? 'Align' : 'Import';
    submit.textContent = !count
      ? 'Import files'
      : count > 1
        ? `${action} ${count} files`
        : tracks
          ? 'Align audio'
          : 'Open project';
    submit.disabled = !count || rows.some((row) => unpaired(row) || missing(row));
    cancel.textContent = ids.length ? 'Done' : 'Cancel';
  }

  function render() {
    if (!rows.includes(selected)) selected = rows.find(missing) || rows.find(audio);
    form.classList.toggle('empty-import', !rows.length);
    $('import-language').hidden = $('import-editor').hidden = !selected;
    const value = selected?.text || '';
    if (editor.value !== value) editor.value = value;
    const choices = rows
      .map((r, i) => (missing(r) ? `<option value="${i}">${escape(r.file.name)}</option>` : ''))
      .join('');
    const multi = rows.filter(audio).length > 1;
    list.innerHTML = rows
      .map((row, index) => {
        const name = escape(row.file.name);
        const info = unpaired(row)
          ? 'Needs audio'
          : !audio(row)
            ? 'Saved project'
            : missing(row)
              ? 'Needs transcript'
              : row.source || 'Transcript added';
        const type = unpaired(row) ? 'FileText' : audio(row) ? 'FileAudio2' : 'FolderClosed';
        const interactive = audio(row) && multi;
        const tag = interactive ? 'button' : 'div';
        return `<div role="listitem" class="row import-row" data-index="${index}">
        <${tag} class="row import-file" ${interactive ? `aria-pressed="${row === selected}" aria-controls="import-editor"` : ''}>
          ${icon(type)}<span><strong ${row === selected ? 'id="active-import"' : ''} title="${name}">${name}</strong>
          <small class="${missing(row) || unpaired(row) ? 'needed' : ''}">${escape(info)}</small></span>
        </${tag}>
        ${unpaired(row) && choices ? `<select aria-label="Pair ${name} with audio"><option value="">Pair with…</option>${choices}</select>` : ''}
        <button class="icon sm" title="Remove" aria-label="Remove ${name}">${icon('X')}</button>
      </div>`;
      })
      .join('');
    if (selected) {
      editor.setAttribute('aria-describedby', 'active-import');
      const current = $('active-import').closest('.import-row').getBoundingClientRect();
      const box = list.getBoundingClientRect();
      if (current.top < box.top) list.scrollTop += current.top - box.top;
      if (current.bottom > box.bottom) list.scrollTop += current.bottom - box.bottom;
    }
    updateButton();
  }

  function busy(value) {
    form.inert = value;
    pending(value);
    if (value) problem('');
  }

  async function add(incoming, target) {
    if (form.inert || !incoming.length) return;
    busy(true);
    const errors = [];
    for (const file of incoming) {
      try {
        const row = await readFile(file, !!target);
        if (target) pair(target, row);
        else rows.push(row);
      } catch (e) {
        errors.push(file.name + ' — ' + e.message);
      }
    }
    // Never overwrite a pasted transcript or guess between multiple candidates.
    for (const text of rows.filter(unpaired)) {
      const candidates = rows.filter((r) => missing(r) && r.key === text.key);
      if (candidates.length === 1) pair(candidates[0], text);
    }
    const tracks = rows.filter(audio),
      texts = rows.filter(unpaired);
    if (tracks.length === 1 && missing(tracks[0]) && texts.length === 1) pair(tracks[0], texts[0]);
    selected = target || rows.find(missing) || selected;
    busy(false);
    render();
    if (errors.length) problem(errors[0] + (errors.length > 1 ? ` (+${errors.length - 1} more)` : ''));
    else if (rows.length && rows.every((row) => row.kind === 'backup')) submit.click();
    else if (selected && missing(selected) && matchMedia('(pointer:fine)').matches) editor.focus();
  }

  list.onclick = (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    const index = Number(button.closest('[data-index]').dataset.index);
    if (button.classList.contains('import-file')) selected = rows[index];
    else rows.splice(index, 1);
    problem('');
    render();
    if (selected) editor.focus();
    else $('pick-files').focus();
  };
  list.onchange = ({ target }) => {
    if (!target.value) return;
    selected = rows[Number(target.value)];
    pair(selected, rows[Number(target.closest('[data-index]').dataset.index)]);
    render();
  };
  editor.oninput = () => {
    const wasMissing = missing(selected);
    selected.text = editor.value;
    if (wasMissing !== missing(selected)) {
      selected.source = '';
      render();
    }
  };
  $('pick-files').onclick = () => picker.click();
  $('attach-text').onclick = () => attach.click();
  for (const input of [picker, attach])
    input.onchange = () => {
      add([...input.files], input === attach ? selected : null);
      input.value = '';
    };

  const controller = new AbortController();
  const options = { signal: controller.signal };
  modal.addEventListener(
    'dragover',
    (event) => {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      form.classList.add('drag-over');
    },
    options,
  );
  modal.addEventListener(
    'dragleave',
    (event) => {
      if (!modal.contains(event.relatedTarget)) form.classList.remove('drag-over');
    },
    options,
  );
  modal.addEventListener(
    'drop',
    (event) => {
      if (!event.dataTransfer.files.length) return;
      event.preventDefault();
      event.stopPropagation();
      form.classList.remove('drag-over');
      add([...event.dataTransfer.files]);
    },
    options,
  );

  cancel.onclick = close;
  modal.addEventListener(
    'close',
    () => {
      controller.abort();
      if (ids.length) imported(ids).catch((e) => toast(e.message));
    },
    { once: true },
  );
  submit.onclick = async () => {
    busy(true);
    const failed = [],
      code = $('batch-language').value;
    let error;
    for (const [i, row] of rows.entries()) {
      submit.textContent = rows.length > 1 ? `Importing ${i + 1} of ${rows.length}…` :
        row.kind === 'backup' ? 'Opening…' : 'Importing…';
      const info = { ext: row.ext, name: row.name, transcript: row.text, language: code };
      try {
        ids.push((await request('projects', info, row.file)).id);
      } catch (e) {
        failed.push(row);
        error ||= row.file.name + ' — ' + e.message;
      }
    }
    busy(false);
    if (!failed.length) return close();
    rows = failed;
    render();
    problem((ids.length ? `${ids.length} saved. ` : '') + error);
  };
  if (files.length) return add([...files]);
}
