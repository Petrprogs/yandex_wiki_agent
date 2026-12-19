# Publishing the extensions to stores

Packages: `./scripts/package-extensions.sh` → `dist/yandex-wiki-agent-chrome.zip`,
`dist/yandex-wiki-agent-firefox.zip` (manifest.json at zip root).

Both listings point users to this repository for the matching MCP server.

## Firefox (AMO) — signing + listed publication

Firefox requires extensions to be signed by Mozilla. Two paths:

### A. Automated with web-ext (needs AMO API keys)

1. Create an AMO account: https://addons.mozilla.org → Log in.
2. Get API credentials: https://addons.mozilla.org/en-US/developers/addon/api/key/
   (you get a JWT **issuer** and **secret**).
3. Save them locally (git-ignored file, never commit):
   ```bash
   cat > amo.env <<'EOF'
   AMO_JWT_ISSUER=your-issuer
   AMO_JWT_SECRET=your-secret
   EOF
   source amo.env
   ```
4. Sign + submit (listed channel = public store listing, goes to review):
   ```bash
   ./scripts/package-extensions.sh
   npx -y web-ext sign \
     --source-dir extension-firefox \
     --artifacts-dir dist \
     --api-key "$AMO_JWT_ISSUER" --api-secret "$AMO_JWT_SECRET" \
     --id "yandex-wiki-bridge@local"
   ```
   The signed `.xpi` lands in `dist/`. First run creates the listing with
   default metadata — fill in name/summary/description in the AMO developer hub.

### B. Manual upload

Developer Hub → Submit a New Add-on → upload `dist/yandex-wiki-agent-firefox.zip`
→ it gets signed after review and listed (or unlisted if you choose that;
unlisted still gives you a signed .xpi for direct installs).

### Listing texts (готовые)

- **Name:** Yandex Wiki Agent Bridge
- **Summary (EN):** Browser bridge letting a local AI agent search and read Yandex Wiki pages through your logged-in browser session.
- **Summary (RU):** Мост браузера: локальный ИИ-агент ищет и читает страницы Yandex Wiki через вашу залогиненную сессию.
- **Description:** Connects this browser to the local `yandex_wiki_agent` MCP server (https://github.com/Petrprogs/yandex_wiki_agent). The server forwards search/page requests; the extension executes them in a background wiki.yandex.ru tab using your existing login. No data leaves your machine except requests to wiki.yandex.ru that you/your agent initiate; no analytics, no remote servers.
- **Category:** Productivity
- **Privacy:** no data collection (matches `data_collection_permissions: ["none"]`).
- **Support URL:** https://github.com/Petrprogs/yandex_wiki_agent

Review typically takes a few days. After approval, users install the signed
version from AMO and Firefox auto-updates it.

## Chrome Web Store

1. Pay the one-time $5 developer fee and register:
   https://chrome.google.com/webstore/devdashboard
2. **New item** → upload `dist/yandex-wiki-agent-chrome.zip`.
3. Fill the listing using the texts above (same name/summary/description),
   category **Productivity**, single-purpose statement:
   "Bridges a local MCP server to the user's logged-in Yandex Wiki session
   in this browser."
4. Privacy practices:
   - Data collected: none (no personal/auth/payment data; no analytics).
   - The extension talks only to (a) wiki.yandex.ru pages the user/agent
     opens, and (b) a user-configured local WebSocket bridge
     (`ws://127.0.0.1:28766` by default) on the user's own machine.
   - Permission justifications:
     - `tabs` — open/reuse a background wiki tab, detect login redirects;
     - `scripting` — run fetch/extract code in the wiki page context;
     - `storage` — save bridge settings and captured gateway headers locally;
     - `offscreen` — keep the local bridge WebSocket alive under MV3;
     - `webRequest` — read CSRF/org headers from the page's own gateway
       requests (read-only);
     - host `wiki.yandex.ru` — the site itself.
5. Submit for review (typically a few days). Store-hosted items update
   automatically; no `update_url` needed in MV3.

## Versioning

Bump `version` in both manifests together (`extension/manifest.json`,
`extension-firefox/manifest.json`), rebuild packages, and upload the new
zip/.xpi the same way. Store review is required for every version bump.
