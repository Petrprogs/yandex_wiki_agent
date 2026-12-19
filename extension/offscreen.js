// Offscreen document — owns the durable WebSocket to the wiki MCP server.
//
// WHY: an MV3 service worker is killed by Chrome shortly after it goes idle
// (and whenever the browser window is minimized), so a WebSocket living in
// the SW dies constantly. This page is a real extension page: it stays alive
// while active, and server pings keep the socket open. Tool calls are relayed
// to the service worker via chrome.runtime messages (wkr_call / wkr_get_caps).

const DEFAULT_SERVER = "ws://127.0.0.1:28766/ws/worker";

let ws = null;
let reconnectTimer = null;
let reconnectDelay = 1000;
let settings = { enabled: false, serverUrl: DEFAULT_SERVER, token: "" };

function normalizeWorkerUrl(url) {
  let u = String(url || "").trim().replace(/\/+$/, "");
  u = u.replace(/^http:/, "ws:").replace(/^https:/, "wss:");
  if (u && !/\/ws\/worker$/.test(u)) u += "/ws/worker";
  return u;
}

function send(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    try { ws.send(JSON.stringify(msg)); } catch {}
  }
}

function setStatus(connected, error) {
  try {
    chrome.storage.local.set({ wkrStatus: { connected, error: error || null, at: Date.now() } });
  } catch {}
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, 30000);
}

function connect() {
  if (!settings.enabled) return;
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  const url = normalizeWorkerUrl(settings.serverUrl);
  if (!url) return;
  let socket;
  try { socket = new WebSocket(url); } catch (err) {
    setStatus(false, err.message);
    scheduleReconnect();
    return;
  }
  ws = socket;

  socket.onopen = async () => {
    reconnectDelay = 1000;
    let caps = null;
    try { caps = await chrome.runtime.sendMessage({ type: "wkr_get_caps" }); } catch {}
    const capsTools = (caps && Array.isArray(caps.tools) && caps.tools) || [];
    send({
      type: "hello",
      token: settings.token,
      caps: { source: "Расширение chrome", tools: capsTools },
    });
  };

  socket.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    switch (msg && msg.type) {
      case "ping":
        send({ type: "pong" });
        break;
      case "hello_ok":
        setStatus(true);
        break;
      case "hello_err":
        setStatus(false, msg.error);
        try { socket.close(); } catch {}
        break;
      case "kick":
        setStatus(false, msg.reason);
        try { socket.close(); } catch {}
        break;
      case "call": {
        if (!msg.id) break;
        (async () => {
          try {
            const resp = await chrome.runtime.sendMessage({
              type: "wkr_call",
              id: msg.id,
              tool: msg.tool,
              args: msg.args || {},
            });
            if (resp && resp.error != null) send({ type: "result", id: msg.id, error: resp.error });
            else if (resp) send({ type: "result", id: msg.id, data: resp.data });
            else send({ type: "result", id: msg.id, error: "нет ответа от обработчика" });
          } catch (err) {
            send({ type: "result", id: msg.id, error: (err && err.message) || String(err) });
          }
        })();
        break;
      }
    }
  };

  socket.onclose = () => {
    if (ws === socket) ws = null;
    setStatus(false);
    scheduleReconnect();
  };

  socket.onerror = () => { try { socket.close(); } catch {} };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return;
  if (msg.type === "wkr_connect") {
    settings = msg.settings || settings;
    reconnectDelay = 1000;
    connect();
    sendResponse({ ok: true });
    return;
  }
  if (msg.type === "wkr_disconnect") {
    settings = { ...settings, enabled: false };
    if (ws) { try { ws.close(); } catch {} }
    ws = null;
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
    setStatus(false);
    sendResponse({ ok: true });
    return;
  }
  if (msg.type === "wkr_status") {
    sendResponse({
      enabled: !!settings.enabled,
      connected: !!(ws && ws.readyState === WebSocket.OPEN),
      connecting: !!(ws && ws.readyState === WebSocket.CONNECTING),
    });
    return;
  }
});

chrome.storage.local.get(
  { worker: { enabled: false, serverUrl: DEFAULT_SERVER, token: "" } },
  (cfg) => {
    settings = cfg.worker || settings;
    if (settings.enabled) connect();
  }
);

// Watchdog: if the socket silently dies (e.g. the page was frozen), reconnect.
setInterval(() => {
  if (settings.enabled && !(ws && ws.readyState === WebSocket.OPEN)) connect();
}, 10000);
