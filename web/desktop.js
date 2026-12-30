// The desktop hosts own their file pickers. A page can request a dialog but
// cannot choose a local path, and the browser edition never uses these hooks.
const mac = window.webkit?.messageHandlers?.cadence;
const win = window.chrome?.webview;
export const desktop = !!(mac || win);
const pending = new Map();
let seq = 0;

export function nativeAction(action, options = {}) {
  const request = { ...options, action, seq: ++seq };
  if (mac) return mac.postMessage(request);
  return new Promise((resolve, reject) => {
    pending.set(request.seq, resolve);
    try {
      win.postMessage(request);
    } catch (error) {
      pending.delete(request.seq);
      reject(error);
    }
  });
}

export async function connectDesktop(opened, flush) {
  if (!desktop) return;
  window.cadence = {
    opened,
    async prepareToClose() {
      let ok = false;
      try {
        ok = await flush();
      } catch {}
      if (win) win.postMessage({ action: 'closeResult', ok, seq: ++seq });
      return ok;
    },
  };
  win?.addEventListener('message', ({ data }) => {
    if (data.action === 'opened') return opened(data.result);
    pending.get(data.seq)?.(data.result);
    pending.delete(data.seq);
  });
  await nativeAction('ready');
}
