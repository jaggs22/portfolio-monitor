/* Moat Monitor desktop: the same app as the web version, in its own window, with access to the user's files.
   - The app's pages ship inside the installer and load from app://moat/, so the window opens instantly and offline.
   - Calls to /api/* go to the live Moat Monitor server, so prices, filings, models and research stay the same for everyone.
   - The pages reach the computer only through the small bridge in preload.cjs. */
'use strict';
const { app, BrowserWindow, protocol, net, ipcMain, dialog, shell, Menu, safeStorage, session } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const { extractFile } = require('./extract');
const mcp = require('./mcp');
let autoUpdater = null;
try { ({ autoUpdater } = require('electron-updater')); } catch (e) { /* development run */ }

const API_BASE = (process.env.MOAT_API_BASE || 'https://portfolio-monitor.jagannadh-rao22.workers.dev').replace(/\/$/, '');
const ORIGIN = 'app://moat';
const WEB = app.isPackaged ? path.join(process.resourcesPath, 'web') : path.join(__dirname, '..', '..', 'public');
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.json': 'application/json',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.webmanifest': 'application/manifest+json', '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  '.woff2': 'font/woff2', '.ico': 'image/x-icon' };

protocol.registerSchemesAsPrivileged([{ scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, stream: true } }]);
app.setAppUserModelId('com.moatmonitor.desktop');
if (!app.requestSingleInstanceLock()) app.quit();

let win = null;
const userFile = (n) => path.join(app.getPath('userData'), n);
const readJson = (n, d) => { try { return JSON.parse(fs.readFileSync(userFile(n), 'utf8')); } catch (e) { return d; } };
const writeJson = (n, v) => { try { fs.mkdirSync(app.getPath('userData'), { recursive: true }); fs.writeFileSync(userFile(n), JSON.stringify(v)); } catch (e) { /* ignore */ } };

/* ---------- app:// : pages, /api relayed to the server ----------
   Pages come from the live server when it says this version of the app can use them (desktop-web.json), so most
   changes reach everyone the next time they open the app; otherwise, and offline, the copy inside the app is used. */
let liveWeb = false;
const cmpVer = (a, b) => { const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number); for (let i = 0; i < 3; i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) - (y[i] || 0); } return 0; };
async function decideLiveWeb() {
  if (process.env.MOAT_BUNDLED_ONLY) return false;
  try {
    const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 3000);
    const r = await net.fetch(API_BASE + '/desktop-web.json', { signal: ctl.signal, cache: 'no-store' });
    clearTimeout(t);
    if (!r.ok) return false;
    const j = await r.json();
    return !!(j && j.live !== false && cmpVer(app.getVersion(), j.minShell || '0.0.0') >= 0);
  } catch (e) { return false; }
}
async function handle(req) {
  const u = new URL(req.url);
  if (u.pathname.startsWith('/api/')) {
    const init = { method: req.method, headers: req.headers, redirect: 'follow' };
    if (!['GET', 'HEAD'].includes(req.method)) { init.body = req.body; init.duplex = 'half'; }
    try {
      return await net.fetch(API_BASE + u.pathname + u.search, init);
    } catch (e) {
      return new Response(JSON.stringify({ error: 'offline', detail: String(e && e.message || e) }), { status: 503, headers: { 'content-type': 'application/json' } });
    }
  }
  let rel = decodeURIComponent(u.pathname);
  if (rel === '/' || rel === '') rel = '/index.html';
  if (liveWeb && !/(^|\/)sw\.js$/.test(rel)) {
    try {
      const r = await net.fetch(API_BASE + rel, { cache: 'no-cache' });
      if (r.ok) return new Response(await r.arrayBuffer(), { status: 200, headers: { 'content-type': TYPES[path.extname(rel).toLowerCase()] || r.headers.get('content-type') || 'application/octet-stream', 'cache-control': 'no-cache' } });
    } catch (e) { /* offline: fall through to the bundled copy */ }
  }
  const file = path.normalize(path.join(WEB, rel));
  if (!file.startsWith(WEB)) return new Response('Forbidden', { status: 403 });
  try {
    const body = await fs.promises.readFile(file);
    return new Response(body, { status: 200, headers: { 'content-type': TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream', 'cache-control': 'no-cache' } });
  } catch (e) {
    return new Response('Not found', { status: 404 });
  }
}

/* ---------- window ---------- */
function createWindow() {
  const st = readJson('window.json', { width: 1360, height: 900 });
  win = new BrowserWindow({
    width: st.width || 1360, height: st.height || 900, x: st.x, y: st.y, minWidth: 900, minHeight: 620,
    title: 'Moat Monitor', backgroundColor: '#f7f6f3', show: false,
    icon: path.join(__dirname, '..', 'build', 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: true }
  });
  if (st.max) win.maximize();
  win.once('ready-to-show', () => win.show());
  const save = () => { if (!win || win.isDestroyed()) return; const b = win.getNormalBounds(); writeJson('window.json', Object.assign(b, { max: win.isMaximized() })); };
  win.on('close', save);
  // Links to other sites open in the user's browser, never inside the app window.
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/i.test(url)) shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (!url.startsWith(ORIGIN)) { e.preventDefault(); if (/^https?:/i.test(url)) shell.openExternal(url); } });
  win.loadURL(ORIGIN + '/');
}

function menu() {
  const mac = process.platform === 'darwin';
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(mac ? [{ role: 'appMenu' }] : []),
    { label: 'File', submenu: [{ label: 'Open document…', accelerator: 'CmdOrCtrl+O', click: () => win && win.webContents.send('desktop:menu', 'open-document') }, { type: 'separator' }, mac ? { role: 'close' } : { role: 'quit' }] },
    { role: 'editMenu' },
    { label: 'View', submenu: [{ role: 'reload' }, { role: 'forceReload' }, { role: 'toggleDevTools' }, { type: 'separator' }, { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
    { role: 'windowMenu' },
    { role: 'help', submenu: [{ label: 'Open Moat Monitor on the web', click: () => shell.openExternal(API_BASE) }] }
  ]));
}

/* ---------- bridge ---------- */
ipcMain.on('desktop:version', (e) => { e.returnValue = app.getVersion(); });
ipcMain.handle('desktop:api-base', () => API_BASE);
ipcMain.handle('desktop:open-external', (e, url) => { if (/^https?:\/\//i.test(String(url))) return shell.openExternal(String(url)); return null; });

const FILTERS = [{ name: 'Documents', extensions: ['pdf', 'docx', 'xlsx', 'xlsm', 'xls', 'csv', 'tsv', 'txt', 'md', 'json', 'png', 'jpg', 'jpeg', 'webp'] }];
ipcMain.handle('desktop:pick-files', async () => {
  const r = await dialog.showOpenDialog(win, { title: 'Add documents', properties: ['openFile', 'multiSelections'], filters: FILTERS });
  if (r.canceled) return [];
  return Promise.all(r.filePaths.slice(0, 10).map(extractFile));
});
ipcMain.handle('desktop:read-paths', async (e, paths) => Promise.all((paths || []).slice(0, 10).filter((p) => typeof p === 'string' && fs.existsSync(p)).map(extractFile)));
ipcMain.handle('desktop:save-file', async (e, name, bytes) => {
  const safe = String(name || 'file').replace(/[\\/:*?"<>|]/g, ' ');
  const r = await dialog.showSaveDialog(win, { defaultPath: path.join(app.getPath('downloads'), safe) });
  if (r.canceled || !r.filePath) return { saved: false };
  await fs.promises.writeFile(r.filePath, Buffer.from(bytes));
  shell.showItemInFolder(r.filePath);
  return { saved: true, path: r.filePath };
});

// OAuth with a one-time local callback: the provider sends the user back to 127.0.0.1, which only this app listens on.
ipcMain.handle('desktop:loopback-auth', (e, template) => new Promise((resolve) => {
  const srv = http.createServer((req, res) => {
    const u = new URL(req.url, 'http://127.0.0.1');
    if (u.pathname !== '/callback') { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
    res.end('<!doctype html><meta charset="utf-8"><title>Moat Monitor</title><body style="font:16px system-ui;padding:48px;color:#1d1d1b">Signed in. You can close this tab and go back to Moat Monitor.</body>');
    done({ code: u.searchParams.get('code'), error: u.searchParams.get('error') });
  });
  const timer = setTimeout(() => done({ error: 'timeout' }), 5 * 60 * 1000);
  function done(v) { clearTimeout(timer); srv.close(); if (win) { if (win.isMinimized()) win.restore(); win.focus(); } resolve(v); }
  srv.listen(0, '127.0.0.1', () => {
    const cb = `http://127.0.0.1:${srv.address().port}/callback`;
    const url = String(template).replace('{callback}', encodeURIComponent(cb));
    if (!/^https:\/\//.test(url)) return done({ error: 'bad_url' });
    shell.openExternal(url);
  });
}));

// Keys for the user's own AI accounts, encrypted with the operating system's key store.
ipcMain.handle('desktop:secret-set', (e, k, v) => {
  const all = readJson('secrets.json', {});
  if (v === null || v === undefined || v === '') delete all[k];
  else all[k] = safeStorage.isEncryptionAvailable() ? safeStorage.encryptString(String(v)).toString('base64') : null;
  writeJson('secrets.json', all);
  return safeStorage.isEncryptionAvailable();
});
ipcMain.handle('desktop:secret-get', (e, k) => {
  const v = readJson('secrets.json', {})[k];
  if (!v || !safeStorage.isEncryptionAvailable()) return null;
  try { return safeStorage.decryptString(Buffer.from(v, 'base64')); } catch (x) { return null; }
});

// Custom tool servers (MCP). The page never sees commands' secrets; it gets names, tools and status.
ipcMain.handle('mcp:list', () => mcp.list());
ipcMain.handle('mcp:save', (e, s) => mcp.save(s));
ipcMain.handle('mcp:remove', (e, id) => mcp.remove(id));
ipcMain.handle('mcp:enable', (e, id, on) => mcp.setEnabled(id, on));
ipcMain.handle('mcp:allow', (e, id, tool, on) => mcp.setAllow(id, tool, on));
ipcMain.handle('mcp:test', (e, id) => mcp.test(id));
ipcMain.handle('mcp:tools', () => mcp.tools());
ipcMain.handle('mcp:call', (e, serverId, tool, args) => mcp.call(serverId, tool, args));
app.on('before-quit', () => { mcp.shutdown(); });

/* ---------- automatic updates (GitHub Releases) ---------- */
let updateReady = null;
function setupUpdates() {
  if (!autoUpdater || !app.isPackaged) return;
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.on('update-downloaded', (info) => { updateReady = info.version; if (win) win.webContents.send('desktop:update', { version: info.version }); });
  autoUpdater.on('error', () => { /* offline or no release yet: try again later */ });
  const check = () => autoUpdater.checkForUpdates().catch(() => {});
  setTimeout(check, 8000);
  setInterval(check, 4 * 60 * 60 * 1000);
}
ipcMain.handle('desktop:update-status', () => ({ ready: updateReady, version: app.getVersion() }));
ipcMain.handle('desktop:update-install', () => { if (updateReady && autoUpdater) { setImmediate(() => autoUpdater.quitAndInstall(false, true)); return true; } return false; });

app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
app.whenReady().then(async () => {
  protocol.handle('app', handle);
  liveWeb = await decideLiveWeb();
  setupUpdates();
  // The pages may only talk to the app itself and to the AI providers a user connects.
  session.defaultSession.setPermissionRequestHandler((wc, perm, cb) => cb(perm === 'clipboard-sanitized-write'));
  menu();
  createWindow();
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
