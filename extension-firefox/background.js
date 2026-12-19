// Yandex Wiki Agent Bridge (Firefox, MV2) — worker extension.
//
// Same behaviour as the Chrome MV3 variant in ../extension/, adapted to
// Firefox MV2 specifics:
//   - persistent background page owns the WebSocket directly (no service
//     worker to get killed, no offscreen document needed);
//   - page work runs via injected content.js + tabs.sendMessage;
//   - gateway headers (x-csrf-token / x-org-id / x-collab-org-id) are
//     captured from the page's own requests via webRequest — Firefox needs
//     the webRequestBlocking permission to expose requestHeaders, the
//     listener itself never modifies anything;
//   - promise-based browser.* APIs throughout.
//
// Flow: open a BACKGROUND wiki.yandex.ru tab (never hijack the active tab),
// wait for captured gateway headers, POST the search from the page context
// (live session cookies), or extract window.__DATA__ for a page fetch. On
// 401/403 reload the tab once for fresh headers; if the tab landed on a
// login page, bring it to front and report AUTH_REQUIRED.

const DEFAULT_SERVER = "ws://127.0.0.1:28766/ws/worker";
const WIKI_HOME = "https://wiki.yandex.ru/";
const GATEWAY_HEADERS = ["x-csrf-token", "x-org-id", "x-collab-org-id"];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- Tools advertised to the MCP server on hello --------------------------

const WIKI_TOOLS = [
  {
    name: "wiki_search",
    source: "yandex_wiki",
    description:
      "Поиск по Yandex Wiki через gateway API из контекста живой вкладки браузера. Возвращает сырой ответ gateway ({results:[...]}); фильтрацию по типу страниц делает сервер.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Поисковый запрос" },
        page_id: { type: "integer", default: 1 },
        page_size: { type: "integer", default: 10 },
        order_by: { type: "string", enum: ["relevancy", "modified_date", "creation_date"], default: "relevancy" },
        highlight: { type: "boolean", default: false },
        filters: { type: "object", description: "Фильтры gateway, напр. {type:'page', show_obsolete:false, cluster:'...'}" },
      },
      required: ["query"],
    },
  },
  {
    name: "wiki_fetch_page",
    source: "yandex_wiki",
    description:
      "Открывает страницу Yandex Wiki в фоновой вкладке и возвращает {title, content (YFM), url} из window.__DATA__. Конвертацию в GFM делает сервер.",
    inputSchema: {
      type: "object",
      properties: {
        url: { type: "string", description: "Полный URL страницы wiki.yandex.ru" },
      },
      required: ["url"],
    },
  },
  {
    name: "wiki_worker_status",
    source: "yandex_wiki",
    description: "Статус расширения: версия, есть ли вкладка wiki, возраст кэша gateway-заголовков.",
    inputSchema: { type: "object", properties: {} },
  },
];

// ---- Gateway header cache (captured from the page's own requests) ---------

let gwCache = { headers: {}, at: 0 };
let gwCacheLoaded = false;

async function loadGatewayCache() {
  if (gwCacheLoaded) return gwCache;
  gwCacheLoaded = true;
  try {
    const s = await browser.storage.local.get({ gwHeaders: { headers: {}, at: 0 } });
    if (s.gwHeaders && s.gwHeaders.headers) gwCache = s.gwHeaders;
  } catch {}
  return gwCache;
}

async function getGatewayCache() {
  await loadGatewayCache();
  return gwCache;
}

// "blocking" is required in Firefox for requestHeaders to be exposed; the
// listener only reads headers and returns undefined (no modification).
browser.webRequest.onBeforeSendHeaders.addListener(
  (details) => {
    const found = {};
    for (const h of details.requestHeaders || []) {
      const name = String(h.name || "").toLowerCase();
      if (GATEWAY_HEADERS.includes(name) && h.value) found[name] = h.value;
    }
    if (!Object.keys(found).length) return undefined;
    gwCache = { headers: { ...gwCache.headers, ...found }, at: Date.now() };
    gwCacheLoaded = true;
    browser.storage.local.set({ gwHeaders: gwCache }).catch(() => {});
    return undefined;
  },
  { urls: ["https://wiki.yandex.ru/.gateway/*"] },
  ["requestHeaders", "blocking"]
);

async function waitForFreshHeaders(sinceTs, timeoutMs) {
  const start = Date.now();
  let cache = await getGatewayCache();
  while (Date.now() - start < timeoutMs) {
    if (cache.at > sinceTs) return cache;
    await sleep(300);
    cache = await getGatewayCache();
  }
  return cache;
}

// ---- Auth detection ---------------------------------------------------------

function isAuthUrl(u) {
  try {
    const url = new URL(u);
    const h = url.hostname;
    return (
      h === "auth.cloud.yandex.ru" ||
      h === "passport.yandex.ru" ||
      h.startsWith("adfs.") ||
      h.includes(".adfs.") ||
      url.pathname.includes("/adfs/") ||
      url.pathname.includes("showcaptcha") ||
      url.pathname.startsWith("/auth") ||
      url.pathname.startsWith("/login")
    );
  } catch {
    return false;
  }
}

async function activateTab(tabId) {
  try {
    await browser.tabs.update(tabId, { active: true });
    const tab = await browser.tabs.get(tabId);
    if (tab.windowId != null) await browser.windows.update(tab.windowId, { focused: true });
  } catch {}
}

async function assertLoggedInTab(tabId) {
  let tab;
  try {
    tab = await browser.tabs.get(tabId);
  } catch {
    return;
  }
  if (tab && isAuthUrl(tab.url || "")) {
    await activateTab(tabId);
    throw new Error(
      "AUTH_REQUIRED: вкладка ушла на страницу входа (" + String(tab.url).slice(0, 120) +
      "). Войдите в аккаунт в этой вкладке и повторите запрос."
    );
  }
}

// ---- Self-opened tab management (never hijack the user's active tab) -------

const OWN_TAB_IDLE_MS = 90000;
const ownTabs = new Map(); // tabId -> {lastUsed, inUse, timer}
if (browser.tabs?.onRemoved) browser.tabs.onRemoved.addListener((tabId) => {
  const r = ownTabs.get(tabId);
  if (r) clearTimeout(r.timer);
  ownTabs.delete(tabId);
});

function trackOwnTab(tabId) {
  if (!ownTabs.has(tabId)) ownTabs.set(tabId, { lastUsed: Date.now(), inUse: 0, timer: null });
  touchOwnTab(tabId);
}
function touchOwnTab(tabId) {
  const r = ownTabs.get(tabId);
  if (!r) return;
  r.lastUsed = Date.now();
  clearTimeout(r.timer);
  r.timer = setTimeout(() => closeOwnTab(tabId), OWN_TAB_IDLE_MS);
}
function holdOwnTab(tabId) {
  const r = ownTabs.get(tabId);
  if (r) r.inUse++;
}
function releaseOwnTab(tabId) {
  const r = ownTabs.get(tabId);
  if (r) { r.inUse = Math.max(0, r.inUse - 1); touchOwnTab(tabId); }
}
async function closeOwnTab(tabId) {
  const r = ownTabs.get(tabId);
  if (!r) return;
  if (r.inUse > 0) { touchOwnTab(tabId); return; }
  let tab;
  try { tab = await browser.tabs.get(tabId); } catch { ownTabs.delete(tabId); return; }
  if (tab.active) { touchOwnTab(tabId); return; } // user switched to it — it is theirs now
  ownTabs.delete(tabId);
  clearTimeout(r.timer);
  browser.tabs.remove(tabId).catch(() => {});
}
async function sweepOwnTabs() {
  for (const tabId of [...ownTabs.keys()]) {
    const r = ownTabs.get(tabId);
    if (r && !r.inUse && Date.now() - r.lastUsed > OWN_TAB_IDLE_MS) await closeOwnTab(tabId);
  }
}

async function waitPageProgress(tabId, timeout = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    try {
      const t = await browser.tabs.get(tabId);
      if (t.status === "complete") return;
    } catch { return; }
    await sleep(250);
  }
}

async function ensureTab(url) {
  await sweepOwnTabs();
  const tabs = await browser.tabs.query({ url: ["*://wiki.yandex.ru/*"] });
  // Prefer our own background tab, then any background tab; never the active one.
  let tab = tabs.find((t) => !t.active && ownTabs.has(t.id)) || tabs.find((t) => !t.active);
  if (!tab) {
    tab = await browser.tabs.create({ url, active: false });
    trackOwnTab(tab.id);
  } else if (tab.url !== url) {
    if (ownTabs.has(tab.id)) touchOwnTab(tab.id);
    await browser.tabs.update(tab.id, { url });
  }
  await waitPageProgress(tab.id);
  return tab.id;
}

// ---- Page execution via injected content.js + tabs.sendMessage -------------

async function injectContent(tabId) {
  try {
    await browser.scripting.executeScript({
      target: { tabId },
      files: ["content.js"],
    });
    return true;
  } catch (err) {
    console.error("[bridge] content.js injection failed:", err.message);
    return false;
  }
}

async function execOnTab(tabId, command, params) {
  holdOwnTab(tabId);
  try {
    let lastErr = null;
    for (let attempt = 0; attempt < 3; attempt++) {
      await injectContent(tabId);
      try {
        const res = await browser.tabs.sendMessage(tabId, { type: "wiki_command", command, params });
        if (!res || res.ok !== true) throw new Error((res && res.error) || "нет ответа от вкладки");
        return res.data;
      } catch (err) {
        lastErr = err;
        if (attempt < 2) await sleep(800);
      }
    }
    throw new Error("не удалось выполнить " + command + " на вкладке: " +
      ((lastErr && lastErr.message) || "unknown error"));
  } finally {
    releaseOwnTab(tabId);
  }
}

// ---- Tool implementations -----------------------------------------------------

async function doWikiSearch(params) {
  const query = String(params?.query || "").trim();
  if (!query) throw new Error("query обязателен");
  const payload = {
    query,
    page_id: params.page_id ?? 1,
    page_size: params.page_size ?? 10,
    order_by: params.order_by || "relevancy",
    highlight: !!params.highlight,
    filters: params.filters || { type: "page", show_obsolete: false },
  };

  const tabId = await ensureTab(WIKI_HOME);
  await assertLoggedInTab(tabId);

  // Gateway headers are captured from the page's own requests. If the tab was
  // already loaded before this addon session (or headers are old), there is
  // nothing fresh to capture — reload the tab to force new gateway requests.
  let cache = await getGatewayCache();
  if (!cache.at || Date.now() - cache.at > 5 * 60 * 1000) {
    const before = cache.at || 0;
    try { await browser.tabs.reload(tabId); } catch {}
    await waitPageProgress(tabId);
    await assertLoggedInTab(tabId);
    cache = await waitForFreshHeaders(before, 8000);
  } else {
    cache = await waitForFreshHeaders(Date.now() - 30000, 3000);
  }
  let res = await execOnTab(tabId, "search_fetch", { payload, headers: cache.headers });

  if (res.status === 401 || res.status === 403 || /NEED_RESET/.test(res.text || "")) {
    // Stale CSRF/org headers — reload the tab so the page fetches fresh ones.
    const before = (await getGatewayCache()).at || 0;
    try { await browser.tabs.reload(tabId); } catch {}
    await waitPageProgress(tabId);
    await assertLoggedInTab(tabId);
    cache = await waitForFreshHeaders(before, 8000);
    res = await execOnTab(tabId, "search_fetch", { payload, headers: cache.headers });
  }

  if (res.status === 401 || res.status === 403) {
    await activateTab(tabId);
    throw new Error(
      "AUTH_REQUIRED: gateway отклонил запрос со статусом " + res.status +
      " (сессия истекла?). Вкладка wiki выведена на передний план — перевойдите в аккаунт и повторите."
    );
  }
  let parsed;
  try {
    parsed = JSON.parse(res.text);
  } catch {
    throw new Error("wiki_search: ответ gateway не JSON (статус " + res.status + "): " +
      String(res.text || "").slice(0, 200));
  }
  if (!parsed || !Array.isArray(parsed.results)) {
    throw new Error("wiki_search: gateway не вернул results (статус " + res.status + "): " +
      String(res.text || "").slice(0, 300));
  }
  return parsed;
}

async function doFetchPage(params) {
  const url = String(params?.url || "").trim();
  if (!/^https:\/\/wiki\.yandex\.ru\//i.test(url)) {
    throw new Error("URL должен начинаться с https://wiki.yandex.ru/");
  }
  const tabId = await ensureTab(url);
  await assertLoggedInTab(tabId);
  let data;
  try {
    data = await execOnTab(tabId, "extract_page", null);
  } catch (firstErr) {
    // Tab may have navigated/discarded between injection and reply — one
    // clean reload + retry recovers from stale content-script state.
    try { await browser.tabs.reload(tabId); } catch {}
    await waitPageProgress(tabId);
    await assertLoggedInTab(tabId);
    await sleep(500);
    data = await execOnTab(tabId, "extract_page", null);
  }
  if (!data || !data.found) {
    await activateTab(tabId);
    throw new Error(
      "AUTH_REQUIRED: страница не отдала window.__DATA__ (" +
      String((data && data.href) || url).slice(0, 160) +
      "). Возможно, требуется вход или страницы не существует. Вкладка выведена на передний план."
    );
  }
  return { title: data.title || "", content: data.content || "", url: data.href || url };
}

async function doStatus() {
  const cache = await getGatewayCache();
  const tabs = await browser.tabs.query({ url: ["*://wiki.yandex.ru/*"] }).catch(() => []);
  return {
    connected: true,
    version: browser.runtime.getManifest().version,
    wikiTabs: tabs.length,
    gatewayHeadersCached: !!cache.at,
    gatewayHeadersAgeSec: cache.at ? Math.round((Date.now() - cache.at) / 1000) : null,
  };
}

async function handleCommand(tool, args) {
  switch (tool) {
    case "wiki_search": return doWikiSearch(args || {});
    case "wiki_fetch_page": return doFetchPage(args || {});
    case "wiki_worker_status": return doStatus();
    default: throw new Error("неизвестная команда: " + tool);
  }
}

// ---- Worker channel: socket lives directly in the persistent background page

let workerSettings = { enabled: false, serverUrl: DEFAULT_SERVER, token: "" };
let wkrWs = null;
let wkrConnecting = false;
let wkrReconnectTimer = null;
let wkrReconnectDelay = 1000;
let wkrError = null;

function normalizeWorkerUrl(url) {
  let u = String(url || "").trim().replace(/\/+$/, "");
  u = u.replace(/^http:/, "ws:").replace(/^https:/, "wss:");
  if (u && !/\/ws\/worker$/.test(u)) u += "/ws/worker";
  return u;
}

function sendWorker(msg) {
  if (wkrWs && wkrWs.readyState === WebSocket.OPEN) {
    try { wkrWs.send(JSON.stringify(msg)); } catch {}
  }
}

function connectWorker() {
  if (!workerSettings.enabled) return;
  if (wkrConnecting) return;
  if (wkrWs && (wkrWs.readyState === WebSocket.OPEN || wkrWs.readyState === WebSocket.CONNECTING)) return;
  if (wkrReconnectTimer) return; // a retry is already scheduled
  wkrConnecting = true;
  wkrError = null;
  const url = normalizeWorkerUrl(workerSettings.serverUrl);
  if (!/^wss?:\/\//i.test(url)) {
    wkrConnecting = false;
    wkrError = "некорректный адрес сервера";
    scheduleWorkerReconnect();
    return;
  }
  let socket;
  try { socket = new WebSocket(url); } catch (err) {
    wkrConnecting = false;
    wkrError = err.message;
    scheduleWorkerReconnect();
    return;
  }
  wkrWs = socket;
  wireWorker(socket, url);
}

function wireWorker(socket, url) {
  socket.onopen = () => {
    wkrConnecting = false;
    wkrReconnectDelay = 1000;
    sendWorker({
      type: "hello",
      token: workerSettings.token,
      caps: {
        source: "Расширение firefox " + browser.runtime.getManifest().version,
        tools: WIKI_TOOLS,
      },
    });
  };

  socket.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    if (!msg || !msg.type) return;
    if (msg.type === "ping") { sendWorker({ type: "pong" }); return; }
    if (msg.type === "hello_ok") { wkrError = null; return; }
    if (msg.type === "hello_err") {
      wkrError = msg.error || "hello rejected";
      try { socket.close(); } catch {}
      return;
    }
    if (msg.type === "kick") {
      wkrError = msg.reason || "kicked";
      try { socket.close(); } catch {}
      return;
    }
    if (msg.type === "call" && msg.id) {
      try {
        const data = await handleCommand(msg.tool, msg.args || {});
        sendWorker({ type: "result", id: msg.id, data });
      } catch (err) {
        sendWorker({ type: "result", id: msg.id, error: (err && err.message) || String(err) });
      }
    }
  };

  socket.onclose = () => {
    if (wkrWs === socket) wkrWs = null;
    wkrConnecting = false;
    scheduleWorkerReconnect();
  };

  socket.onerror = () => { try { socket.close(); } catch {} };
}

function scheduleWorkerReconnect() {
  if (!workerSettings.enabled) return;
  clearTimeout(wkrReconnectTimer);
  wkrReconnectTimer = setTimeout(() => {
    wkrReconnectTimer = null;
    connectWorker();
  }, wkrReconnectDelay);
  wkrReconnectDelay = Math.min(wkrReconnectDelay * 2, 30000);
}

function stopWorker() {
  wkrError = null;
  clearTimeout(wkrReconnectTimer);
  wkrReconnectTimer = null;
  if (wkrWs) { try { wkrWs.close(); } catch {} wkrWs = null; }
  wkrConnecting = false;
}

function ensureWorkerConnected() {
  if (!workerSettings.enabled) return;
  if (wkrWs && (wkrWs.readyState === WebSocket.OPEN || wkrWs.readyState === WebSocket.CONNECTING)) return;
  if (wkrConnecting || wkrReconnectTimer) return;
  wkrReconnectDelay = 1000;
  connectWorker();
}
setInterval(ensureWorkerConnected, 10000);

// ---- Runtime messages (popup) -------------------------------------------------

browser.runtime.onMessage.addListener(async (msg) => {
  if (!msg || !msg.type) return undefined;
  if (msg.type === "get_status") {
    return {
      worker: {
        enabled: workerSettings.enabled,
        connected: !!(wkrWs && wkrWs.readyState === WebSocket.OPEN),
        connecting: wkrConnecting,
        serverUrl: workerSettings.serverUrl,
        error: wkrError,
      },
    };
  }
  if (msg.type === "set_worker") {
    const serverUrl = String(msg.serverUrl || "").trim();
    const token = String(msg.token || "").trim();
    const enabled = !!msg.enabled;
    if (enabled && !/^wss?:\/\//i.test(serverUrl) && !/^https?:\/\//i.test(serverUrl)) {
      return { ok: false, error: "адрес должен начинаться с http(s):// или ws(s)://" };
    }
    workerSettings = { enabled, serverUrl: serverUrl || DEFAULT_SERVER, token };
    wkrError = null;
    try { await browser.storage.local.set({ worker: workerSettings }); } catch {}
    if (enabled) {
      wkrReconnectDelay = 1000;
      connectWorker();
    } else {
      stopWorker();
    }
    return { ok: true, ...workerSettings };
  }
  return undefined;
});

// ---- Boot -------------------------------------------------------------------

browser.storage.local
  .get({ worker: { enabled: false, serverUrl: DEFAULT_SERVER, token: "" } })
  .then((cfg) => {
    workerSettings = cfg.worker || workerSettings;
    if (workerSettings.enabled) connectWorker();
  })
  .catch(() => {});
