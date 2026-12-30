import { $, icon, escape, toast } from './common.js';

export const modal = $('modal');
export function close() {
  modal.close();
}
export function show(title, bodyHTML, footerHTML = '', className = '') {
  modal.onkeydown = null;
  modal.className = className;
  modal.innerHTML =
    '<div class="dialog-head"><h2 id="dialog-title">' +
    escape(title) +
    '</h2><div class="spacer"></div><button aria-label="Close" class="icon" id="dismiss">' +
    icon('X') +
    '</button></div>' +
    '<div class="dialog-body">' +
    bodyHTML +
    '</div><div class="problem" id="problem" role="alert" hidden></div>' +
    (footerHTML ? '<div class="dialog-actions">' + footerHTML + '</div>' : '');
  modal.oncancel = null;
  $('dismiss').onclick = close;
  if (!modal.open) modal.showModal();
  modal.querySelector('[autofocus]')?.focus();
}
export function problem(msg) {
  if (!modal.open) return toast(msg);
  $('problem').textContent = msg;
  $('problem').hidden = !msg;
}
export function pending(state) {
  modal.querySelectorAll('.dialog-actions button,#dismiss').forEach((el) => (el.disabled = state));
  modal.oncancel = state ? (e) => e.preventDefault() : null;
}
export function submit(title, body, button, fn, style = 'primary', cls = '') {
  show(
    title,
    body,
    '<button class="btn plain" id="cancel">Cancel</button><button class="btn ' +
      style +
      '" id="ok">' +
      button +
      '</button>',
    cls,
  );
  $('cancel').onclick = close;
  const btn = $('ok');
  btn.onclick = async () => {
    pending(true);
    try {
      await fn();
      if (btn.isConnected) close();
    } catch (e) {
      problem(e.message);
    } finally {
      if (btn.isConnected) pending(false);
    }
  };
  modal.onkeydown = (e) => {
    if (e.key === 'Enter' && e.target.matches('input:not([type=checkbox])')) {
      e.preventDefault();
      btn.click();
    }
  };
}
modal.addEventListener('close', () => {
  if (!modal.open) {
    modal.innerHTML = '';
    modal.onkeydown = null;
  }
});
