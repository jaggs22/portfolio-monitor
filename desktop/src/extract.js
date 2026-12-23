/* Turns an uploaded file into text the model can read, by type: PDF (page by page, so answers can cite a page),
   Word, Excel and CSV (sheet by sheet, as tab-separated rows), and plain text. Images are returned as data URLs for
   models that read images. Every result says whether it was cut short. Runs in the main process only. */
'use strict';
const fs = require('fs');
const path = require('path');

const MAX_CHARS = 400000; // about 100k tokens: enough for a 60-page broker report
const MAX_BYTES = 60 * 1024 * 1024;
const TEXT = new Set(['.txt', '.md', '.json', '.csv', '.tsv', '.html', '.htm', '.xml', '.yaml', '.yml']);
const SHEET = new Set(['.xlsx', '.xlsm', '.xls', '.ods']);
const IMAGE = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif' };

function cap(text) {
  const t = String(text || '').replace(/\u0000/g, '');
  return t.length > MAX_CHARS ? { text: t.slice(0, MAX_CHARS), truncated: true } : { text: t, truncated: false };
}

async function pdf(buf) {
  const pdfjs = await import('pdfjs-dist/legacy/build/pdf.mjs');
  const task = pdfjs.getDocument({ data: new Uint8Array(buf), isEvalSupported: false, useSystemFonts: false, disableFontFace: true, verbosity: 0 });
  const doc = await task.promise;
  const pages = [];
  let total = 0;
  for (let i = 1; i <= doc.numPages; i++) {
    const page = await doc.getPage(i);
    const tc = await page.getTextContent();
    // Rebuild lines from positioned text runs so tables keep their rows.
    const lines = [];
    let y = null, line = [];
    for (const it of tc.items) {
      if (!('str' in it)) continue;
      const iy = Math.round(it.transform[5]);
      if (y !== null && Math.abs(iy - y) > 2) { lines.push(line.join(' ').replace(/\s+/g, ' ').trim()); line = []; }
      y = iy;
      if (it.str.trim()) line.push(it.str);
      if (it.hasEOL) { lines.push(line.join(' ').replace(/\s+/g, ' ').trim()); line = []; y = null; }
    }
    if (line.length) lines.push(line.join(' ').replace(/\s+/g, ' ').trim());
    const text = lines.filter(Boolean).join('\n');
    pages.push(text);
    total += text.length;
    page.cleanup();
    if (total > MAX_CHARS) break;
  }
  const n = doc.numPages;
  try { await (doc.destroy ? doc.destroy() : task.destroy()); } catch (e) { /* ignore */ }
  const joined = pages.map((t, i) => `[Page ${i + 1}]\n${t}`).join('\n\n');
  const c = cap(joined);
  return { kind: 'pdf', pages: n, text: c.text, truncated: c.truncated || pages.length < n, scanned: total < 40 * n };
}

async function word(buf) {
  const mammoth = require('mammoth');
  const r = await mammoth.extractRawText({ buffer: buf });
  return Object.assign({ kind: 'word' }, cap(r.value));
}

function sheet(buf) {
  const XLSX = require('xlsx');
  const wb = XLSX.read(buf, { type: 'buffer', cellDates: true, cellFormula: false });
  const parts = wb.SheetNames.map((n) => `[Sheet ${n}]\n` + XLSX.utils.sheet_to_csv(wb.Sheets[n], { FS: '\t', blankrows: false, strip: true }));
  return Object.assign({ kind: 'sheet', sheets: wb.SheetNames }, cap(parts.join('\n\n')));
}

async function extractFile(file) {
  const stat = fs.statSync(file);
  const name = path.basename(file);
  const ext = path.extname(file).toLowerCase();
  const base = { name, size: stat.size, ext };
  if (stat.size > MAX_BYTES) return Object.assign(base, { status: 'too_large', note: `Over ${MAX_BYTES / 1048576} MB` });
  const buf = fs.readFileSync(file);
  try {
    if (ext === '.pdf') return Object.assign(base, { status: 'ok' }, await pdf(buf));
    if (ext === '.docx') return Object.assign(base, { status: 'ok' }, await word(buf));
    if (SHEET.has(ext)) return Object.assign(base, { status: 'ok' }, sheet(buf));
    if (IMAGE[ext]) return Object.assign(base, { status: 'ok', kind: 'image', text: '', truncated: false, dataUrl: `data:${IMAGE[ext]};base64,${buf.toString('base64')}` });
    if (TEXT.has(ext)) return Object.assign(base, { status: 'ok', kind: 'text' }, cap(buf.toString('utf8')));
    return Object.assign(base, { status: 'unsupported', note: 'This file type cannot be read yet' });
  } catch (e) {
    return Object.assign(base, { status: 'error', note: e && e.message ? e.message : String(e) });
  }
}

module.exports = { extractFile, MAX_CHARS };
