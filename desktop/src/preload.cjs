/* The only bridge between the app's pages and the computer. Pages get these functions and nothing else:
   no Node, no file system, no shell. */
'use strict';
const { contextBridge, ipcRenderer, webUtils } = require('electron');
const pathOf = (f) => { try { return webUtils.getPathForFile(f); } catch (e) { return ''; } };

contextBridge.exposeInMainWorld('desktop', {
  platform: process.platform,
  version: ipcRenderer.sendSync('desktop:version'),
  // Opens the system file picker and returns each chosen file read as text (PDF, Word, Excel, CSV, text, images).
  pickFiles: () => ipcRenderer.invoke('desktop:pick-files'),
  // Reads files the user dropped on the window (paths come from the drop, never from the page).
  readDropped: (files) => ipcRenderer.invoke('desktop:read-paths', Array.from(files || []).map(pathOf).filter(Boolean)),
  // Shows the system Save dialog for bytes the app made (for example an Excel model).
  saveFile: (name, bytes) => ipcRenderer.invoke('desktop:save-file', name, bytes),
  openExternal: (url) => ipcRenderer.invoke('desktop:open-external', url),
  // Sign-in through the system browser with a one-time local callback (OAuth with PKCE).
  loopbackAuth: (authUrlTemplate) => ipcRenderer.invoke('desktop:loopback-auth', authUrlTemplate),
  // Encrypted with the operating system's key store (Windows DPAPI, macOS Keychain).
  secretSet: (k, v) => ipcRenderer.invoke('desktop:secret-set', k, v),
  secretGet: (k) => ipcRenderer.invoke('desktop:secret-get', k),
  apiBase: () => ipcRenderer.invoke('desktop:api-base'),
  onMenu: (cb) => ipcRenderer.on('desktop:menu', (e, what) => cb(what))
});

