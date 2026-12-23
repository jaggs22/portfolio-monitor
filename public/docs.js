/* docs.js: the investor's own documents (broker reports, models, notes) that the chat can read.
   Files are read on this device: in the desktop app by the app itself (PDF page by page, Word, Excel sheet by sheet),
   in the browser only plain text and CSV. The text is kept in this device's IndexedDB and never sent to our server
   except as part of a chat message the user sends. */
(function () {
  'use strict';
  // One library per signed-in account on this device.
  const DB = () => 'moat-docs' + ((window.UI && UI.store.account() && UI.store.account().id) ? '-' + UI.store.account().id : ''), ST = 'docs';
  let dbp = null, cache = null;
  const open = () => dbp || (dbp = new Promise((res, rej) => {
    const r = indexedDB.open(DB(), 1);
    r.onupgradeneeded = () => r.result.createObjectStore(ST, { keyPath: 'id' });
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  }));
  const tx = async (mode, fn) => { const db = await open(); return new Promise((res, rej) => { const t = db.transaction(ST, mode); const out = fn(t.objectStore(ST)); t.oncomplete = () => res(out && out.result !== undefined ? out.result : out); t.onerror = () => rej(t.error); }); };

  async function list() {
    if (cache) return cache;
    try { cache = (await tx('readonly', (s) => s.getAll())) || []; } catch (e) { cache = []; }
    cache.sort((a, b) => b.at - a.at);
    return cache;
  }
  const meta = (d) => ({ id: d.id, name: d.name, kind: d.kind, pages: d.pages, size: d.size, chars: (d.text || '').length, truncated: d.truncated, at: d.at });
  async function add(results) {
    const saved = [], skipped = [];
    for (const r of results || []) {
      if (!r || r.status !== 'ok' || r.kind === 'image' || !r.text) { skipped.push({ name: r && r.name, why: r && r.status === 'ok' && r.kind === 'image' ? 'Images are not read yet' : (r && r.note) || 'Could not be read' }); continue; }
      const same = (await list()).find((x) => x.name === r.name && x.size === r.size && (x.text || '').length === r.text.length);
      if (same) { same.at = Date.now(); saved.push(same); continue; }
      const d = { id: 'd' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7), name: r.name, kind: r.kind, pages: r.pages || null, size: r.size || null, text: r.text, truncated: !!r.truncated, scanned: !!r.scanned, at: Date.now() };
      try { await tx('readwrite', (s) => s.put(d)); } catch (e) { skipped.push({ name: r.name, why: 'Not enough storage on this device' }); continue; }
      if (cache) cache.unshift(d);
      saved.push(d);
      if (r.scanned) skipped.push({ name: r.name, why: 'Looks like a scanned PDF: little text could be read' });
    }
    return { saved, skipped };
  }
  async function remove(id) { await tx('readwrite', (s) => s.delete(id)); if (cache) cache = cache.filter((d) => d.id !== id); }
  async function get(id) { return (await list()).find((d) => d.id === id) || null; }

  /* Browser fallback: plain text formats only. */
  const TEXTY = /\.(txt|md|csv|tsv|json)$/i;
  function readInBrowser(files) {
    return Promise.all(Array.from(files || []).slice(0, 10).map((f) => (TEXTY.test(f.name)
      ? f.text().then((t) => ({ status: 'ok', kind: 'text', name: f.name, size: f.size, text: t.slice(0, 400000), truncated: t.length > 400000 }))
      : Promise.resolve({ status: 'unsupported', name: f.name, note: 'PDF, Word and Excel files are read in the Moat Monitor desktop app' }))));
  }
  function pick() {
    if (window.desktop && window.desktop.pickFiles) return window.desktop.pickFiles().then(add);
    return new Promise((res) => {
      const i = document.createElement('input');
      i.type = 'file'; i.multiple = true; i.accept = '.txt,.md,.csv,.tsv,.json';
      i.onchange = () => readInBrowser(i.files).then(add).then(res);
      i.click();
    });
  }
  function fromDrop(dt) {
    const files = dt && dt.files ? Array.from(dt.files) : [];
    if (!files.length) return Promise.resolve({ saved: [], skipped: [] });
    if (window.desktop && window.desktop.readDropped) return window.desktop.readDropped(files).then(add);
    return readInBrowser(files).then(add);
  }

  /* The text the model sees: each document whole if it fits, otherwise its start, with page markers kept so answers can cite pages. */
  async function contextBlock(ids, budget) {
    const ds = (await Promise.all((ids || []).map(get))).filter(Boolean);
    if (!ds.length) return '';
    const per = Math.floor(budget / ds.length);
    const parts = ds.map((d) => {
      const cut = d.text.length > per;
      return `=== DOCUMENT: ${d.name}${d.pages ? ` (${d.pages} pages)` : ''}${cut || d.truncated ? ' [shortened to fit]' : ''} ===\n${d.text.slice(0, per)}`;
    });
    return 'DOCUMENTS THE INVESTOR ATTACHED (their own files; quote figures exactly and cite the file name and [Page n] marker; say so when something is not in them):\n\n' + parts.join('\n\n') + '\n\n=== END OF DOCUMENTS ===\n';
  }

  window.Docs = { list, add, remove, get, pick, fromDrop, contextBlock, meta, canReadOffice: !!(window.desktop && window.desktop.pickFiles) };
})();
