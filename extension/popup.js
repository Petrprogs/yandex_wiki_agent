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
  verEl.textContent = "v" + chrome.runtime.getManifest().version;
} catch {
  verEl.textContent = "";
}

function setWorkerStatus(state, text) {
  wkrStatusText.textContent = text;
  wkrDot.className = "dot " + state;
}

function renderStatus() {
  chrome.runtime.sendMessage({ type: "get_status" }, (resp) => {
    if (chrome.runtime.lastError || !resp) {
      setWorkerStatus("bad", "служебный воркер недоступен");
      return;
    }
    const w = resp.worker || {};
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
  });
}

chrome.storage.local.get(
  { worker: { enabled: false, serverUrl: DEFAULT_SERVER, token: "" } },
  (cfg) => {
    wkrEnabled.checked = !!cfg.worker.enabled;
    wkrServer.value = cfg.worker.serverUrl || DEFAULT_SERVER;
    wkrToken.value = cfg.worker.token || "";
  }
);

wkrSave.addEventListener("click", () => {
  const msg = {
    type: "set_worker",
    enabled: wkrEnabled.checked,
    serverUrl: wkrServer.value.trim(),
    token: wkrToken.value.trim(),
  };
  wkrError.hidden = true;
  wkrSave.disabled = true;
  chrome.runtime.sendMessage(msg, (resp) => {
    wkrSave.disabled = false;
    if (chrome.runtime.lastError || !resp) {
      wkrError.textContent = "служебный воркер недоступен";
      wkrError.hidden = false;
      return;
    }
    if (!resp.ok) {
      wkrError.textContent = resp.error || "ошибка сохранения";
      wkrError.hidden = false;
      return;
    }
    renderStatus();
  });
});

renderStatus();
setInterval(renderStatus, 1000);
