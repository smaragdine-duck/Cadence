export const $ = (id) => document.getElementById(id);
export const icon = (id, cls = '') =>
  '<svg class="' + cls + '" aria-hidden="true"><use href="/icons.svg#' + id + '"/></svg>';
export const escape = (text) =>
  String(text).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
export const clamp = (val, min, max) => Math.max(min, Math.min(max, val));
export const ms = (n) => Math.round(n * 1000) / 1000;
export function stamp(t, precision = 3) {
  const n = Math.max(0, Math.round(t * 1000));
  const pad = (num) => String(num).padStart(2, '0');
  return (
    pad(Math.floor(n / 60000)) +
    ':' +
    pad(Math.floor(n / 1000) % 60) +
    (precision
      ? '.' +
        String(n % 1000)
          .padStart(3, '0')
          .slice(0, precision)
      : '')
  );
}
export function active(p) {
  return ['queued', 'aligning'].includes(p?.status);
}
const offline = 'Can’t reach Cadence. Reopen the app and try again.';

// Retain the ID after an interrupted transfer so retrying the same selection
// cannot create another project if the server already saved it.
const pendingImports = new WeakMap();

function sendFile(id, body, metadataSize) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/imports/' + id);
    xhr.setRequestHeader('X-Cadence', '1');
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    if (metadataSize) xhr.setRequestHeader('X-Metadata-Length', String(metadataSize));
    xhr.responseType = 'json';
    xhr.onload = () => {
      if (xhr.status === 201 && xhr.response?.id === id) return resolve(xhr.response);
      if (xhr.status === 409 || (xhr.status === 201 && !xhr.response)) return resolve(null);
      if (xhr.status === 404)
        return reject(Error('Close the previous copy of Cadence and launch the updated app.'));
      reject(Error(xhr.response?.error || 'Couldn’t import this file. Check the recording and try again.'));
    };
    xhr.onerror = xhr.onabort = () => resolve(null);
    xhr.send(body);
  });
}

async function upload(info, file) {
  const id = pendingImports.get(file) || crypto.randomUUID().replaceAll('-', '');
  pendingImports.set(file, id);
  // Send the archive exactly as exported. Avoid a composite file-backed Blob for
  // ordinary projects. Large recordings can still stream from disk.
  let bytes = file;
  if (file.size <= 32 * 1024 ** 2) {
    try {
      bytes = await file.arrayBuffer();
    } catch {
      throw Error('Can’t read this file. Download it to this computer, then select it again.');
    }
  }
  const meta = info.ext === 'cadence' ? null : new Blob([JSON.stringify(info)]);
  const body = meta ? new Blob([meta, bytes]) : bytes;
  for (let attempt = 0; attempt < 2; attempt++) {
    const result = await sendFile(id, body, meta?.size);
    if (result) {
      pendingImports.delete(file);
      return result;
    }
    const projects = await request('projects');
    if (projects.some((project) => project.id === id)) {
      pendingImports.delete(file);
      return { id };
    }
    if (!attempt) await new Promise((resolve) => setTimeout(resolve, 400));
  }
  throw Error('The transfer was interrupted. Check Library, then retry if the file is missing.');
}

export async function request(path, data, file) {
  if (file) return upload(data, file);
  const options = { headers: { 'X-Cadence': '1' } };
  if (data) {
    options.method = 'POST';
    options.body = JSON.stringify(data);
    options.headers['Content-Type'] = 'application/json';
  }
  for (let attempt = 0; ; attempt++) {
    let res, json;
    try {
      res = await fetch('/api/' + path, options);
      if (res.ok && path === 'export') return res;
      json = await res.json();
    } catch {
      // It is safe to repeat reads, including the first open after restoration.
      if (!data && !attempt) continue;
      throw Error(offline);
    }
    if (!res.ok) throw Error(json.error || 'Couldn’t complete the request.');
    return json;
  }
}
let timeout;
export function toast(msg) {
  $('toast').textContent = msg;
  $('toast').hidden = false;
  clearTimeout(timeout);
  timeout = setTimeout(() => ($('toast').hidden = true), 4500);
}
