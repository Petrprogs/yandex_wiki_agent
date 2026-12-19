// Yandex Wiki Agent Bridge — worker extension.
//
// Runs wiki_search / wiki_fetch_page inside the user's real browser: opens a
// BACKGROUND wiki.yandex.ru tab (never hijacks the active tab), executes fetch
// in the page context so the logged-in session (cookies) is used as-is, and
// returns raw results to the MCP server over a localhost WebSocket.
//
// The wiki gateway needs x-csrf-token / x-org-id / x-collab-org-id headers
// that the frontend derives internally (the CSRF header does NOT equal the
// CSRF-TOKEN cookie). We capture them from the page's own gateway requests
// via chrome.webRequest and replay them on our search fetch. On 401/403 we
// reload the tab (fresh headers) and retry once; if still rejected (or the
// tab landed on a login page) we bring the tab to front and report
// AUTH_REQUIRED so the user can log in interactively.
//
// Worker channel mirrors shop-agent-web's Shop Agent Bridge: durable socket
// lives in an offscreen document (MV3 service workers get killed when idle),
// with a direct-in-SW socket fallback when chrome.offscreen is unavailable.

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
    const s = await chrome.storage.local.get({ gwHeaders: { headers: {}, at: 0 } });
    if (s.gwHeaders && s.gwHeaders.headers) gwCache = s.gwHeaders;
  } catch {}
  return gwCache;
}

async function getGatewayCache() {
  await loadGatewayCache();
  return gwCache;
}

function installGatewayCapture() {
  if (!chrome.webRequest?.onBeforeSendHeaders) return;
  chrome.webRequest.onBeforeSendHeaders.addListener(
    (details) => {
      const found = {};
      for (const h of details.requestHeaders || []) {
        const name = String(h.name || "").toLowerCase();
        if (GATEWAY_HEADERS.includes(name) && h.value) found[name] = h.value;
      }
      if (!Object.keys(found).length) return;
      gwCache = { headers: { ...gwCache.headers, ...found }, at: Date.now() };
      gwCacheLoaded = true;
      chrome.storage.local.set({ gwHeaders: gwCache }).catch(() => {});
    },
    { urls: ["https://wiki.yandex.ru/.gateway/*"] },
    ["requestHeaders"]
  );
}
installGatewayCapture();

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
    await chrome.tabs.update(tabId, { active: true });
    const tab = await chrome.tabs.get(tabId);
    if (tab.windowId != null) await chrome.windows.update(tab.windowId, { focused: true });
  } catch {}
}

async function assertLoggedInTab(tabId) {
  let tab;
  try {
    tab = await chrome.tabs.get(tabId);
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
if (chrome.tabs?.onRemoved) chrome.tabs.onRemoved.addListener((tabId) => {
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
  try { tab = await chrome.tabs.get(tabId); } catch { ownTabs.delete(tabId); return; }
  if (tab.active) { touchOwnTab(tabId); return; } // user switched to it — it is theirs now
  ownTabs.delete(tabId);
  clearTimeout(r.timer);
  chrome.tabs.remove(tabId).catch(() => {});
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
      const t = await chrome.tabs.get(tabId);
      if (t.status === "complete") return;
    } catch { return; }
    await sleep(250);
  }
}

async function ensureTab(url) {
  await sweepOwnTabs();
  const tabs = await chrome.tabs.query({ url: ["*://wiki.yandex.ru/*"] });
  // Prefer our own background tab, then any background tab; never the active one.
  let tab = tabs.find((t) => !t.active && ownTabs.has(t.id)) || tabs.find((t) => !t.active);
  if (!tab) {
    tab = await chrome.tabs.create({ url, active: false });
    trackOwnTab(tab.id);
  } else if (tab.url !== url) {
    if (ownTabs.has(tab.id)) touchOwnTab(tab.id);
    await chrome.tabs.update(tab.id, { url });
  }
  await waitPageProgress(tab.id);
  return tab.id;
}

async function execOnTab(tabId, func, arg) {
  holdOwnTab(tabId);
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId },
      func,
      args: [arg],
    });
    const r = results && results[0];
    if (!r || r.result === undefined) throw new Error("executeScript не вернул результат");
    return r.result;
  } finally {
    releaseOwnTab(tabId);
  }
}

// ---- Page-context functions (self-contained, serialized by executeScript) --

async function pageSearchFetch(arg) {
  const headers = { "content-type": "application/json" };
  const gw = (arg && arg.headers) || {};
  for (const k of ["x-csrf-token", "x-org-id", "x-collab-org-id"]) {
    if (gw[k]) headers[k] = gw[k];
  }
  const res = await fetch("https://wiki.yandex.ru/.gateway/root/wiki/search", {
    method: "POST",
    credentials: "include",
    headers,
    body: JSON.stringify(arg.payload),
  });
  const text = await res.text();
  return { status: res.status, href: location.href, text: text.slice(0, 4000000) };
}

function pageExtractPage() {
  const scripts = Array.from(document.querySelectorAll("script")).filter((s) =>
    (s.textContent || "").includes("window.__DATA__")
  );
  if (!scripts.length) return { found: false, href: location.href, docTitle: document.title };
  const rawText = scripts[scripts.length - 1].textContent;
  const stripped = rawText.replace("window.__DATA__ = ", "").trim().replace(/;$/, "");
  for (const candidate of [stripped, stripped.slice(0, -1)]) {
    try {
      const data = JSON.parse(candidate);
      const pages = data.preloadedState.pages;
      const entity = pages.entities[pages.current];
      return {
        found: true,
        href: location.href,
        title: entity.title || "",
        content: entity.content || "",
      };
    } catch {}
  }
  return { found: false, href: location.href, docTitle: document.title, error: "parse failed" };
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
    try { await chrome.tabs.reload(tabId); } catch {}
    await waitPageProgress(tabId);
    await assertLoggedInTab(tabId);
    cache = await waitForFreshHeaders(before, 8000);
  } else {
    cache = await waitForFreshHeaders(Date.now() - 30000, 3000);
  }
  let res = await execOnTab(tabId, pageSearchFetch, { payload, headers: cache.headers });

  if (res.status === 401 || res.status === 403 || /NEED_RESET/.test(res.text || "")) {
    // Stale CSRF/org headers — reload the tab so the page fetches fresh ones.
    const before = (await getGatewayCache()).at || 0;
    try { await chrome.tabs.reload(tabId); } catch {}
    await waitPageProgress(tabId);
    await assertLoggedInTab(tabId);
    cache = await waitForFreshHeaders(before, 8000);
    res = await execOnTab(tabId, pageSearchFetch, { payload, headers: cache.headers });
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
    data = await execOnTab(tabId, pageExtractPage, null);
  } catch (firstErr) {
    try { await chrome.tabs.reload(tabId); } catch {}
    await waitPageProgress(tabId);
    await assertLoggedInTab(tabId);
    await sleep(500);
    data = await execOnTab(tabId, pageExtractPage, null);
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
  const tabs = await chrome.tabs.query({ url: ["*://wiki.yandex.ru/*"] }).catch(() => []);
  return {
    connected: true,
    version: chrome.runtime.getManifest().version,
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

// ---- Worker channel (offscreen primary, SW socket fallback) -----------------

const DEFAULT_SERVER_URL = DEFAULT_SERVER;
let wkrEdition = "offscreen"; // "offscreen" | "sw"
let wkrSocket = null;
let wkrSWConnecting = false;
let wkrSWReconnectTimer = null;
let wkrSWDelay = 1000;
let wkrError = null;
let workerSettings = { enabled: false, serverUrl: DEFAULT_SERVER_URL, token: "" };

function normalizeWorkerUrl(url) {
  let u = String(url || "").trim().replace(/\/+$/, "");
  u = u.replace(/^http:/, "ws:").replace(/^https:/, "wss:");
  if (u && !/\/ws\/worker$/.test(u)) u += "/ws/worker";
  return u;
}

function setWkrError(err) {
  wkrError = err;
  try { chrome.storage.local.set({ wkrStatus: { connected: false, error: err, at: Date.now() } }); } catch {}
}

async function handleServerMessage(msg, send) {
  if (!msg || !msg.type) return;
  if (msg.type === "ping") { send({ type: "pong" }); return; }
  if (msg.type === "hello_ok") { wkrError = null; return; }
  if (msg.type === "hello_err") { setWkrError(msg.error || "hello rejected"); return; }
  if (msg.type === "kick") { setWkrError(msg.reason || "kicked"); return; }
  if (msg.type === "call" && msg.id) {
    try {
      const data = await handleCommand(msg.tool, msg.args || {});
      send({ type: "result", id: msg.id, data });
    } catch (err) {
      send({ type: "result", id: msg.id, error: (err && err.message) || String(err) });
    }
  }
}

function startWorkerChannel() {
  if (!workerSettings.enabled) return;
  if (chrome.offscreen) useOffscreenChannel();
  else useSWChannel();
}

function stopWorkerChannel() {
  wkrError = null;
  clearTimeout(wkrSWReconnectTimer);
  wkrSWReconnectTimer = null;
  if (wkrSocket) { try { wkrSocket.close(); } catch {} wkrSocket = null; }
  chrome.runtime.sendMessage({ type: "wkr_disconnect" }).catch(() => {});
  try { chrome.storage.local.set({ wkrStatus: { connected: false, error: null, at: 0 } }); } catch {}
}

function pingOffscreen(cb) {
  chrome.runtime.sendMessage({ type: "wkr_status" }, (resp) => {
    cb(!chrome.runtime.lastError && !!resp);
  });
}

function useOffscreenChannel() {
  wkrEdition = "offscreen";
  const create = () => {
    chrome.offscreen.createDocument({
      url: "offscreen.html",
      reasons: ["DOM_SCRAPING"],
      justification: "Keep the worker WebSocket alive",
    }).then(() => {
      chrome.runtime.sendMessage({ type: "wkr_connect", settings: workerSettings }).catch(() => {});
    }).catch((err) => {
      console.error("[worker] offscreen create failed:", err.message);
      setWkrError("offscreen: " + err.message);
      useSWChannel();
    });
  };
  if (chrome.runtime.getContexts) {
    chrome.runtime.getContexts({ contextTypes: ["OFFSCREEN_DOCUMENT"] }).then((ctxs) => {
      const exists = (ctxs || []).some((c) => c.url && c.url.includes("offscreen.html"));
      if (exists) {
        pingOffscreen((alive) => {
          if (alive) chrome.runtime.sendMessage({ type: "wkr_connect", settings: workerSettings }).catch(() => {});
          else { chrome.offscreen.closeDocument().catch(() => {}); create(); }
        });
      } else create();
    }).catch(create);
  } else create();
}

function useSWChannel() {
  wkrEdition = "sw";
  wkrError = null;
  connectWorkerSW();
}

function connectWorkerSW() {
  if (!workerSettings.enabled || wkrEdition !== "sw") return;
  if (wkrSWConnecting || (wkrSocket && (wkrSocket.readyState === WebSocket.OPEN || wkrSocket.readyState === WebSocket.CONNECTING))) return;
  wkrSWConnecting = true;
  const url = normalizeWorkerUrl(workerSettings.serverUrl);
  if (!/^wss?:\/\//i.test(url)) {
    wkrSWConnecting = false;
    setWkrError("некорректный адрес сервера");
    scheduleSWReconnect();
    return;
  }
  let socket;
  try { socket = new WebSocket(url); } catch (err) {
    wkrSWConnecting = false;
    setWkrError(err.message);
    scheduleSWReconnect();
    return;
  }
  wkrSocket = socket;
  const send = (m) => { if (socket.readyState === WebSocket.OPEN) { try { socket.send(JSON.stringify(m)); } catch {} } };
  socket.onopen = () => {
    wkrSWConnecting = false;
    wkrSWDelay = 1000;
    send({ type: "hello", token: workerSettings.token, caps: { source: "Расширение chrome " + chrome.runtime.getManifest().version, tools: WIKI_TOOLS } });
  };
  socket.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    await handleServerMessage(msg, send);
    if (msg.type === "hello_err") { try { socket.close(); } catch {} }
  };
  socket.onclose = () => {
    if (wkrSocket === socket) wkrSocket = null;
    wkrSWConnecting = false;
    if (wkrEdition === "sw") scheduleSWReconnect();
  };
  socket.onerror = () => { try { socket.close(); } catch {} };
}

function scheduleSWReconnect() {
  if (wkrEdition !== "sw") return;
  clearTimeout(wkrSWReconnectTimer);
  wkrSWReconnectTimer = setTimeout(() => {
    wkrSWReconnectTimer = null;
    connectWorkerSW();
  }, wkrSWDelay);
  wkrSWDelay = Math.min(wkrSWDelay * 2, 30000);
}

// ---- Runtime messages (popup + offscreen relay) ------------------------------

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return;
  if (msg.type === "get_status") {
    chrome.storage.local.get({ wkrStatus: { connected: false, error: null, at: 0 } }, (s) => {
      const w = s.wkrStatus || {};
      const swConnected = !!(wkrSocket && wkrSocket.readyState === WebSocket.OPEN);
      const recent = !!w.connected && Date.now() - (w.at || 0) < 60000;
      const connected = wkrEdition === "sw" ? swConnected : recent;
      let error = wkrError;
      if (!error) {
        if (wkrEdition === "sw") {
          error = workerSettings.enabled && !swConnected
            ? (wkrSWConnecting ? "подключение к серверу…" : "воркер не подключён (SW)")
            : null;
        } else {
          error = w.error || (workerSettings.enabled && !recent ? "вкладка воркера не подключена" : null);
        }
      }
      sendResponse({
        worker: {
          enabled: workerSettings.enabled,
          connected,
          connecting: wkrSWConnecting,
          serverUrl: workerSettings.serverUrl,
          error,
        },
      });
    });
    return true;
  }
  if (msg.type === "set_worker") {
    const serverUrl = String(msg.serverUrl || "").trim();
    const token = String(msg.token || "").trim();
    const enabled = !!msg.enabled;
    if (enabled && !/^wss?:\/\//i.test(serverUrl) && !/^https?:\/\//i.test(serverUrl)) {
      sendResponse({ ok: false, error: "адрес должен начинаться с http(s):// или ws(s)://" });
      return;
    }
    const settings = { enabled, serverUrl: serverUrl || DEFAULT_SERVER_URL, token };
    chrome.storage.local.set({ worker: settings, wkrStatus: { connected: false, error: null, at: 0 } }, () => {
      workerSettings = settings;
      wkrError = null;
      if (enabled) startWorkerChannel();
      else stopWorkerChannel();
      sendResponse({ ok: true, ...settings });
    });
    return true;
  }
  if (msg.type === "wkr_get_caps") {
    sendResponse({ tools: WIKI_TOOLS });
    return;
  }
  if (msg.type === "wkr_call") {
    (async () => {
      try {
        const data = await handleCommand(msg.tool, msg.args || {});
        sendResponse({ data });
      } catch (err) {
        sendResponse({ error: (err && err.message) || String(err) });
      }
    })();
    return true;
  }
});

// ---- Boot -------------------------------------------------------------------

chrome.storage.local.get(
  { worker: { enabled: false, serverUrl: DEFAULT_SERVER_URL, token: "" } },
  (cfg) => {
    workerSettings = cfg.worker || workerSettings;
    if (workerSettings.enabled) startWorkerChannel();
  }
);
if (chrome.runtime.onStartup) chrome.runtime.onStartup.addListener(() => {
  if (workerSettings.enabled) startWorkerChannel();
});
if (chrome.runtime.onInstalled) chrome.runtime.onInstalled.addListener(() => {
  if (workerSettings.enabled) startWorkerChannel();
});
