// Page-side functions for the Firefox worker (MV2 path, mirrors the Chrome
// extension's in-page functions). Injected into a wiki.yandex.ru tab via
// browser.scripting.executeScript, then driven by tabs.sendMessage commands
// from background.js — the reliable MV2 route in Firefox.
//
// Commands (msg: {type:"wiki_command", command, params} -> {ok, data|error}):
//   "search_fetch"  — POST /.gateway/root/wiki/search with captured gateway
//                     headers; cookies come from the live page session.
//   "extract_page"  — parse window.__DATA__ from the loaded page.

(function () {
  // Single-listener design: background re-injects this file before every
  // command. Re-injection replaces window.__wikiBridgePage with fresh
  // functions, but must NOT register another onMessage listener each time —
  // with several listeners Firefox may resolve sendMessage with the first
  // (stale) listener's undefined response. One listener, registered once,
  // dispatches through the CURRENT window.__wikiBridgePage functions.

  async function doSearchFetch(params) {
    const payload = (params && params.payload) || {};
    const gw = (params && params.headers) || {};
    const headers = { "content-type": "application/json" };
    for (const k of ["x-csrf-token", "x-org-id", "x-collab-org-id"]) {
      if (gw[k]) headers[k] = gw[k];
    }
    // Absolute URL: relative fetch from a Firefox content script has no
    // valid base and throws "is not a valid URL".
    const res = await fetch("https://wiki.yandex.ru/.gateway/root/wiki/search", {
      method: "POST",
      credentials: "include",
      headers,
      body: JSON.stringify(payload),
    });
    const text = await res.text();
    return { status: res.status, href: location.href, text: text.slice(0, 4000000) };
  }

  function doExtractPage() {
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

  window.__wikiBridgePage = { doSearchFetch, doExtractPage };

  if (typeof browser !== "undefined" && browser.runtime && browser.runtime.onMessage) {
    if (!window.__wikiBridgeListenerRegistered) {
      window.__wikiBridgeListenerRegistered = true;
      browser.runtime.onMessage.addListener(async (msg) => {
        if (!msg || msg.type !== "wiki_command") return undefined;
        try {
          const cur = window.__wikiBridgePage || {};
          let data;
          if (msg.command === "search_fetch") data = await cur.doSearchFetch(msg.params || {});
          else if (msg.command === "extract_page") data = cur.doExtractPage();
          else throw new Error("неизвестная команда на вкладке: " + msg.command);
          return { ok: true, data };
        } catch (e) {
          return { ok: false, error: (e && e.message) || String(e) };
        }
      });
    }
  }
})();
