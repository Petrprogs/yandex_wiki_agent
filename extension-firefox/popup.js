const DEFAULT_SERVER = "ws://127.0.0.1:28766/ws/worker";

const wkrEnabled = document.getElementById("enabled");
const wkrServer = document.getElementById("serverUrl");
const wkrToken = document.getElementById("token");
const wkrSave = document.getElementById("saveWorker");
const wkrError = document.getElementById("workerError");
const wkrDot = document.getElementById("wkrDot");
const wkrStatusText = document.getElementById("wkrStatusText");
const verEl = document.getElementById("ver");

try {
  verEl.textContent = "v" + browser.runtime.getManifest().version;
} catch {
  verEl.textContent = "";
}

function setWorkerStatus(state, text) {
  wkrStatusText.textContent = text;
  wkrDot.className = "dot " + state;
}

function renderStatus() {
  browser.runtime.sendMessage({ type: "get_status" }).then((resp) => {
    const w = (resp && resp.worker) || {};
    if (!w.enabled) {
      setWorkerStatus("bad", "воркер выключен");
    } else if (w.connected) {
      setWorkerStatus("ok", "воркер онлайн");
    } else if (w.connecting) {
      setWorkerStatus("pending", "подключение…");
    } else if (w.error) {
      setWorkerStatus("bad", "ошибка: " + w.error);
    } else {
      setWorkerStatus("bad", "воркер офлайн");
    }
  }).catch(() => setWorkerStatus("bad", "служебный воркер недоступен"));
}

browser.storage.local
  .get({ worker: { enabled: false, serverUrl: DEFAULT_SERVER, token: "" } })
  .then((cfg) => {
    wkrEnabled.checked = !!cfg.worker.enabled;
    wkrServer.value = cfg.worker.serverUrl || DEFAULT_SERVER;
    wkrToken.value = cfg.worker.token || "";
  });

wkrSave.addEventListener("click", () => {
  const msg = {
    type: "set_worker",
    enabled: wkrEnabled.checked,
    serverUrl: wkrServer.value.trim(),
    token: wkrToken.value.trim(),
  };
  wkrError.hidden = true;
  wkrSave.disabled = true;
  browser.runtime.sendMessage(msg).then((resp) => {
    wkrSave.disabled = false;
    if (!resp || !resp.ok) {
      wkrError.textContent = (resp && resp.error) || "ошибка сохранения";
      wkrError.hidden = false;
      return;
    }
    renderStatus();
  }).catch(() => {
    wkrSave.disabled = false;
    wkrError.textContent = "служебный воркер недоступен";
    wkrError.hidden = false;
  });
});

renderStatus();
setInterval(renderStatus, 1000);
