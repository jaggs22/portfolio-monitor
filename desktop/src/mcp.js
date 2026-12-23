/* Custom tools for the chat: MCP servers the user adds (a command run on this computer, or a remote server URL).
   The chat's model sees each server's tools and asks to use them; the app asks the user before each call unless the
   user chose "always allow" for that tool. Server settings, including keys in env or headers, are encrypted with the
   operating system's key store. Runs in the main process. */
'use strict';
const { app, safeStorage } = require('electron');
const fs = require('fs');
const path = require('path');
const { Client } = require('@modelcontextprotocol/sdk/client/index.js');
const { StdioClientTransport, getDefaultEnvironment } = require('@modelcontextprotocol/sdk/client/stdio.js');
const { StreamableHTTPClientTransport } = require('@modelcontextprotocol/sdk/client/streamableHttp.js');
const { SSEClientTransport } = require('@modelcontextprotocol/sdk/client/sse.js');

const FILE = () => path.join(app.getPath('userData'), 'mcp.json');
const live = new Map(); // id -> { client, tools, error, connecting }
const MAX_RESULT = 60000;

function load() {
  try {
    const raw = fs.readFileSync(FILE());
    const txt = raw[0] === 0x7b ? raw.toString('utf8') : safeStorage.decryptString(raw);
    return JSON.parse(txt).servers || [];
  } catch (e) { return []; }
}
function store(servers) {
  const txt = JSON.stringify({ servers });
  fs.mkdirSync(path.dirname(FILE()), { recursive: true });
  fs.writeFileSync(FILE(), safeStorage.isEncryptionAvailable() ? safeStorage.encryptString(txt) : Buffer.from(txt));
}
const slug = (s) => String(s || 'server').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 20) || 'server';
// Tool names models accept: letters, digits, _ and -, at most 64.
const qualify = (srv, tool) => `${slug(srv.name)}__${String(tool).replace(/[^A-Za-z0-9_-]/g, '_')}`.slice(0, 64);

function validate(s) {
  if (!s || !s.name || !String(s.name).trim()) throw new Error('Give the server a name');
  if (s.type === 'stdio') { if (!s.command || !String(s.command).trim()) throw new Error('Enter the command that starts the server'); }
  else if (s.type === 'http') { if (!/^https?:\/\//i.test(String(s.url || ''))) throw new Error('Enter the server URL, starting with https://'); }
  else throw new Error('Choose a server type');
}

async function connect(s) {
  const cur = live.get(s.id);
  if (cur && cur.client) return cur;
  if (cur && cur.connecting) return cur.connecting;
  const p = (async () => {
    const client = new Client({ name: 'moat-monitor', version: app.getVersion() }, { capabilities: {} });
    let transport;
    if (s.type === 'stdio') {
      transport = new StdioClientTransport({ command: s.command, args: s.args || [], env: Object.assign(getDefaultEnvironment(), s.env || {}), stderr: 'ignore' });
      await client.connect(transport);
    } else {
      const url = new URL(s.url), opts = { requestInit: { headers: s.headers || {} } };
      try { transport = new StreamableHTTPClientTransport(url, opts); await client.connect(transport); }
      catch (e) { transport = new SSEClientTransport(url, opts); await client.connect(transport); } // older servers
    }
    const tools = [];
    let cursor;
    do { const r = await client.listTools(cursor ? { cursor } : {}); tools.push(...(r.tools || [])); cursor = r.nextCursor; } while (cursor && tools.length < 500);
    const st = { client, tools, error: null };
    client.onclose = () => live.delete(s.id);
    live.set(s.id, st);
    return st;
  })();
  live.set(s.id, { connecting: p });
  try { return await p; } catch (e) { live.set(s.id, { error: String(e && e.message || e) }); throw e; }
}
async function disconnect(id) { const st = live.get(id); live.delete(id); if (st && st.client) { try { await st.client.close(); } catch (e) { /* ignore */ } } }

const publicView = (s) => {
  const st = live.get(s.id) || {};
  return { id: s.id, name: s.name, type: s.type, command: s.command, args: s.args || [], url: s.url, envKeys: Object.keys(s.env || {}), headerKeys: Object.keys(s.headers || {}),
    enabled: s.enabled !== false, allow: s.allow || {}, connected: !!st.client, error: st.error || null,
    tools: (st.tools || []).map((t) => ({ name: t.name, description: (t.description || '').slice(0, 300), qualified: qualify(s, t.name), allowed: !!(s.allow || {})[t.name] })) };
};

const api = {
  list: () => load().map(publicView),
  async save(input) {
    const servers = load();
    const old = servers.find((x) => x.id === input.id);
    const s = Object.assign({ id: input.id || 'm' + Date.now().toString(36), enabled: true, allow: {} }, old || {}, {
      name: String(input.name || '').trim(), type: input.type, command: input.type === 'stdio' ? String(input.command || '').trim() : undefined,
      args: input.type === 'stdio' ? (input.args || []).map(String) : undefined, url: input.type === 'http' ? String(input.url || '').trim() : undefined });
    // Secrets: blank values keep what was stored, so the form never has to show them again.
    const merge = (oldMap, inMap) => { const out = {}; Object.entries(inMap || {}).forEach(([k, v]) => { if (k) out[k] = v === '' && oldMap && oldMap[k] !== undefined ? oldMap[k] : String(v); }); return out; };
    if (s.type === 'stdio') { s.env = merge(old && old.env, input.env); delete s.headers; } else { s.headers = merge(old && old.headers, input.headers); delete s.env; }
    validate(s);
    const i = servers.findIndex((x) => x.id === s.id);
    if (i >= 0) servers[i] = s; else servers.push(s);
    store(servers);
    await disconnect(s.id);
    try { await connect(s); } catch (e) { /* reported in the view */ }
    return publicView(s);
  },
  async remove(id) { await disconnect(id); store(load().filter((x) => x.id !== id)); return true; },
  async setEnabled(id, on) { const servers = load(); const s = servers.find((x) => x.id === id); if (!s) return null; s.enabled = !!on; store(servers); if (!on) await disconnect(id); return publicView(s); },
  async setAllow(id, tool, on) { const servers = load(); const s = servers.find((x) => x.id === id); if (!s) return null; s.allow = s.allow || {}; if (on) s.allow[tool] = true; else delete s.allow[tool]; store(servers); return publicView(s); },
  async test(id) { const s = load().find((x) => x.id === id); if (!s) throw new Error('Not found'); await disconnect(id); try { await connect(s); } catch (e) { /* in view */ } return publicView(s); },
  // Every tool from every switched-on server, in the shape the chat hands to the model.
  async tools() {
    const out = [];
    for (const s of load().filter((x) => x.enabled !== false)) {
      try {
        const st = await connect(s);
        st.tools.forEach((t) => out.push({ qualified: qualify(s, t.name), server: s.name, serverId: s.id, name: t.name, description: t.description || '', inputSchema: t.inputSchema || { type: 'object', properties: {} }, allowed: !!(s.allow || {})[t.name] }));
      } catch (e) { /* a server that fails to start is skipped; the settings show why */ }
    }
    return out;
  },
  async call(serverId, tool, args) {
    const s = load().find((x) => x.id === serverId);
    if (!s || s.enabled === false) throw new Error('That tool server is switched off');
    const st = await connect(s);
    const r = await st.client.callTool({ name: tool, arguments: args || {} }, undefined, { timeout: 120000 });
    const parts = (r.content || []).map((c) => (c.type === 'text' ? c.text : c.type === 'resource' && c.resource && c.resource.text ? c.resource.text : `[${c.type} content]`));
    let text = parts.join('\n');
    if (r.structuredContent && !text) text = JSON.stringify(r.structuredContent);
    const truncated = text.length > MAX_RESULT;
    return { isError: !!r.isError, text: truncated ? text.slice(0, MAX_RESULT) + '\n[result shortened]' : text, truncated };
  },
  async shutdown() { await Promise.all([...live.keys()].map(disconnect)); }
};

module.exports = api;
