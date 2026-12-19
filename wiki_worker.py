"""WebSocket bridge to the browser-extension worker.

The extension (see ``extension/``) runs in the user's real browser, where the
Yandex Wiki session is already logged in. The MCP server forwards wiki calls
to it over a localhost WebSocket; the extension executes ``fetch`` in the
context of a wiki.yandex.ru tab, so cookies/CSRF/antibot are already valid.

Protocol (mirrors shop-agent-web's worker channel, simplified for one user):

    extension -> server: {type:"hello", token, caps:{source, tools:[...]}}
    server -> extension: {type:"hello_ok", workerId} | {type:"hello_err", error}
    server -> extension: {type:"ping"} | {type:"call", id, tool, args} | {type:"kick", reason}
    extension -> server: {type:"pong"} | {type:"result", id, data?, error?}
"""

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, Optional

try:
    import websockets
except ImportError:  # pragma: no cover - only hit when dep is missing
    websockets = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

CALL_TIMEOUT_S = 120
HEARTBEAT_INTERVAL_S = 15
HEARTBEAT_DROP_S = 90

OFFLINE_MSG = (
    "Расширение-воркер Yandex Wiki не подключено. Откройте браузер с расширением "
    "«Yandex Wiki Agent Bridge» (chrome://extensions или about:debugging → включить "
    "воркер в попапе расширения) и проверьте статус инструментом wiki_worker_status."
)
AUTH_MSG = (
    "Сессия Yandex Wiki истекла или требуется вход. Вкладка с wiki.yandex.ru "
    "выведена на передний план — войдите в аккаунт в браузере и повторите запрос."
)


class WorkerOfflineError(RuntimeError):
    """No live extension worker is connected."""


class WorkerAuthError(RuntimeError):
    """The browser session is not logged in to Yandex Wiki."""


class WorkerCallError(RuntimeError):
    """The extension reported an error for a call."""


class WikiBridge:
    """Owns the localhost WebSocket server the extension connects to."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 28766,
        token: Optional[str] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token or None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._server = None
        self._worker: Optional[Dict[str, Any]] = None  # {ws, tools, last_seen}
        self._pending: Dict[str, "asyncio.Future[Any]"] = {}
        self._heartbeat_task: Optional[asyncio.Task] = None

    # -- lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        if websockets is None:
            raise RuntimeError(
                "Пакет 'websockets' не установлен — режим воркера недоступен. "
                "Установите зависимости: pip install -r requirements.txt"
            )
        self._server = await websockets.serve(self._handler, self.host, self.port)
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        logger.info(f"Wiki worker bridge listening on ws://{self.host}:{self.port}/ws/worker")
        if not self.token:
            logger.warning(
                "WIKI_WORKER_TOKEN не задан — мост принимает любое расширение с localhost. "
                "Для личного ПК это нормально; задайте токен, чтобы ограничить доступ."
            )

    async def stop(self) -> None:
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
        if self._worker:
            try:
                await self._worker["ws"].send(
                    json.dumps({"type": "kick", "reason": "server shutdown"})
                )
                await self._worker["ws"].close()
            except Exception:
                pass
            self._worker = None
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- connection handling ----------------------------------------------

    async def _handler(self, ws) -> None:
        worker: Dict[str, Any] = {"ws": ws, "tools": [], "last_seen": time.monotonic()}
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                worker["last_seen"] = time.monotonic()
                mtype = msg.get("type")
                if mtype == "hello":
                    if self.token and msg.get("token") != self.token:
                        await ws.send(json.dumps(
                            {"type": "hello_err", "error": "неверный токен воркера"}
                        ))
                        await ws.close()
                        return
                    worker["tools"] = (msg.get("caps") or {}).get("tools") or []
                    # A reconnecting extension replaces the stale entry (e.g. MV3
                    # service worker was suspended and reconnected with a new socket).
                    if self._worker and self._worker["ws"] is not ws:
                        logger.info("worker reconnected — replacing stale entry")
                        self._fail_pending("воркер переподключился")
                    self._worker = worker
                    tool_names = [t.get("name") for t in worker["tools"] if isinstance(t, dict)]
                    logger.info(f"worker connected: {tool_names}")
                    await ws.send(json.dumps({"type": "hello_ok", "workerId": "wkr_local"}))
                elif mtype == "pong":
                    pass  # last_seen already updated
                elif mtype == "result":
                    fut = self._pending.pop(msg.get("id"), None)
                    if fut is None or fut.done():
                        continue
                    if msg.get("error") is not None:
                        fut.set_exception(self._map_error(str(msg["error"])))
                    else:
                        fut.set_result(msg.get("data"))
                # is_live bookkeeping is handled via last_seen
        except Exception as e:
            logger.debug(f"worker socket closed: {e}")
        finally:
            if self._worker is worker:
                self._worker = None
                logger.info("worker disconnected")
                self._fail_pending("воркер отключился")

    def _fail_pending(self, reason: str) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(WorkerOfflineError(f"{OFFLINE_MSG} ({reason})"))
        self._pending.clear()

    @staticmethod
    def _map_error(error: str) -> RuntimeError:
        if error.startswith("AUTH_REQUIRED"):
            return WorkerAuthError(AUTH_MSG)
        return WorkerCallError(error)

    async def _heartbeat_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(HEARTBEAT_INTERVAL_S)
                w = self._worker
                if not w:
                    continue
                if time.monotonic() - w["last_seen"] > HEARTBEAT_DROP_S:
                    logger.info("heartbeat drop: worker silent too long")
                    try:
                        await w["ws"].close()
                    except Exception:
                        pass
                    continue
                try:
                    await w["ws"].send(json.dumps({"type": "ping"}))
                except Exception:
                    try:
                        await w["ws"].close()
                    except Exception:
                        pass
        except asyncio.CancelledError:
            raise

    # -- calls -------------------------------------------------------------

    def _is_live(self) -> bool:
        w = self._worker
        return bool(w and time.monotonic() - w["last_seen"] < HEARTBEAT_DROP_S)

    def status(self) -> Dict[str, Any]:
        w = self._worker
        tools = []
        age = None
        if w:
            tools = [t.get("name") for t in w["tools"] if isinstance(t, dict)]
            age = round(time.monotonic() - w["last_seen"], 1)
        return {
            "transport": "worker",
            "connected": self._is_live(),
            "tools": tools,
            "last_seen_age_s": age,
            "bridge": f"ws://{self.host}:{self.port}/ws/worker",
            "listening": self._server is not None,
        }

    async def call(self, tool: str, args: Dict[str, Any], timeout: float = CALL_TIMEOUT_S) -> Any:
        if not self._is_live():
            raise WorkerOfflineError(OFFLINE_MSG)
        call_id = "call-" + uuid.uuid4().hex
        fut: "asyncio.Future[Any]" = asyncio.get_running_loop().create_future()
        self._pending[call_id] = fut
        try:
            await self._worker["ws"].send(json.dumps(
                {"type": "call", "id": call_id, "tool": tool, "args": args or {}}
            ))
        except Exception as e:
            self._pending.pop(call_id, None)
            raise WorkerOfflineError(f"{OFFLINE_MSG} ({e})") from e
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(call_id, None)
            raise WorkerCallError(
                f"Расширение не ответило за {int(timeout)}s (инструмент {tool}). "
                "Проверьте, что браузер открыт и вкладка wiki загрузилась."
            )

    def call_sync(self, tool: str, args: Dict[str, Any], timeout: float = CALL_TIMEOUT_S) -> Any:
        """Synchronous wrapper for executor threads (handler loop keeps running)."""
        if self._loop is None:
            raise WorkerOfflineError(OFFLINE_MSG)
        fut = asyncio.run_coroutine_threadsafe(self.call(tool, args, timeout), self._loop)
        return fut.result(timeout=timeout + 15)


# -- module-level singleton -------------------------------------------------

_bridge: Optional[WikiBridge] = None


def set_bridge(bridge: WikiBridge) -> None:
    global _bridge
    _bridge = bridge


def get_bridge() -> WikiBridge:
    if _bridge is None:
        raise WorkerOfflineError(OFFLINE_MSG)
    return _bridge


def bridge_from_env() -> WikiBridge:
    return WikiBridge(
        host=os.getenv("WIKI_BRIDGE_HOST", "127.0.0.1"),
        port=int(os.getenv("WIKI_BRIDGE_PORT", "28766")),
        token=os.getenv("WIKI_WORKER_TOKEN") or None,
    )
