// Copies the web app (../public) into desktop/web so the installer ships the same pages, minus the service worker.
const fs = require('fs'), path = require('path');
const src = path.join(__dirname, '..', '..', 'public'), dst = path.join(__dirname, '..', 'web');
fs.rmSync(dst, { recursive: true, force: true });
fs.cpSync(src, dst, { recursive: true, filter: (p) => !/(^|[\\/])sw\.js$/.test(p) });
console.log('web copied to', dst);
