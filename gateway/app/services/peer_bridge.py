from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlparse

import httpx
import websockets
from fastapi import WebSocket

from gateway.app import config
from gateway.app.db import db_session, utc_now_iso
from gateway.app.services.local_runtime import local_runtime


def parse_invite_string(raw_invite: str) -> tuple[str, str]:
    """Parse 'sijaj://<url>|<code>' or plain '<url>|<code>' into (gateway_url, pair_code)."""
    cleaned = raw_invite.strip()
    if cleaned.lower().startswith("sijaj://"):
        cleaned = cleaned[len("sijaj://") :]
    if "|" in cleaned:
        url_part, code_part = cleaned.rsplit("|", 1)
        return url_part.strip().rstrip("/"), code_part.strip()
    return cleaned.rstrip("/"), ""


class WsNodeRegistry:
    """Host-side registry of outbound-connected peer SIYAJ apps over WebSocket."""

    def __init__(self) -> None:
        self._sockets: dict[str, WebSocket] = {}
        self._pending: dict[str, asyncio.Queue[dict[str, Any]]] = {}

    def register(self, node_id: str, ws: WebSocket) -> None:
        self._sockets[node_id] = ws

    def unregister(self, node_id: str) -> None:
        self._sockets.pop(node_id, None)

    def is_connected(self, node_id: str) -> bool:
        return node_id in self._sockets

    def connected_ids(self) -> set[str]:
        return set(self._sockets.keys())

    def handle_incoming_message(self, node_id: str, payload: dict[str, Any]) -> None:
        mtype = payload.get("type")
        if mtype == "heartbeat":
            now_iso = utc_now_iso()
            with db_session() as conn:
                conn.execute(
                    """
                    UPDATE nodes SET
                        transport = 'ws',
                        gpu_name = COALESCE(?, gpu_name),
                        gpu_vendor = COALESCE(?, gpu_vendor),
                        backend = COALESCE(?, backend),
                        vram_total_mb = ?,
                        vram_free_mb = ?,
                        ram_total_mb = ?,
                        ram_free_mb = ?,
                        cpu_percent = ?,
                        disk_free_gb = ?,
                        idle_seconds = ?,
                        loaded_model = ?,
                        status = CASE WHEN is_drained = 1 THEN 'drained' WHEN active_jobs > 0 THEN 'inferring' ELSE 'idle_ready' END,
                        last_heartbeat_at = ?
                    WHERE id = ?
                    """,
                    (
                        payload.get("gpu_name"),
                        payload.get("gpu_vendor"),
                        payload.get("backend"),
                        int(payload.get("vram_total_mb") or 0),
                        int(payload.get("vram_free_mb") or 0),
                        int(payload.get("ram_total_mb") or 0),
                        int(payload.get("ram_free_mb") or 0),
                        float(payload.get("cpu_percent") or 0.0),
                        float(payload.get("disk_free_gb") or 0.0),
                        int(payload.get("idle_seconds") or 999),
                        str(payload.get("loaded_model") or ""),
                        now_iso,
                        node_id,
                    ),
                )
        elif mtype in ("chat_chunk", "chat_done", "chat_error"):
            req_id = str(payload.get("request_id") or "")
            q = self._pending.get(req_id)
            if q is not None:
                q.put_nowait(payload)

    async def stream_ws_node_completion(
        self,
        node_id: str,
        messages: list[dict[str, str]],
        *,
        model_filename: str = "",
        temperature: float = 0.2,
        timeout_seconds: float = 180.0,
    ) -> AsyncIterator[str]:
        ws = self._sockets.get(node_id)
        if ws is None:
            raise RuntimeError("Peer WebSocket node is disconnected.")

        req_id = str(uuid.uuid4())
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._pending[req_id] = q
        try:
            await ws.send_text(
                json.dumps(
                    {
                        "type": "chat_request",
                        "request_id": req_id,
                        "model": model_filename,
                        "messages": messages,
                        "temperature": temperature,
                    },
                    ensure_ascii=False,
                )
            )
            while True:
                msg = await asyncio.wait_for(q.get(), timeout=timeout_seconds)
                mtype = msg.get("type")
                if mtype == "chat_chunk":
                    text = str(msg.get("text") or "")
                    if text:
                        yield text
                elif mtype == "chat_done":
                    break
                elif mtype == "chat_error":
                    raise RuntimeError(str(msg.get("error") or "Peer inference error"))
        finally:
            self._pending.pop(req_id, None)


class PeerClientBridge:
    """
    Guest-side outbound WebSocket client that connects this SIYAJ desktop app
    to a friend's SIYAJ Gateway (over same Wi-Fi LAN OR free Cloudflare Tunnel).
    """

    def __init__(self) -> None:
        self.config_path: Path = config.DATA_DIR / "peer_link.json"
        self.state: str = "disconnected"  # disconnected | connecting | connected | reconnecting | error
        self.gateway_url: str = ""
        self.node_id: str = ""
        self.node_token: str = ""
        self.display_name: str = ""
        self.jobs_served: int = 0
        self.last_error: str = ""
        self._task: asyncio.Task[None] | None = None
        self._stop_flag: bool = False

    def _save(self) -> None:
        self.config_path.write_text(
            json.dumps(
                {
                    "gateway_url": self.gateway_url,
                    "node_id": self.node_id,
                    "node_token": self.node_token,
                    "display_name": self.display_name,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def _build_ws_url(self) -> str:
        parsed = urlparse(self.gateway_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return f"{scheme}://{parsed.netloc}/api/v1/nodes/ws"

    async def connect(
        self,
        *,
        invite: str = "",
        gateway_url: str = "",
        pair_code: str = "",
        display_name: str = "",
    ) -> dict[str, Any]:
        if invite.strip():
            inv_url, inv_code = parse_invite_string(invite)
            gateway_url = gateway_url or inv_url
            pair_code = pair_code or inv_code

        gw = gateway_url.strip().rstrip("/")
        code = pair_code.strip()
        if not gw or not code:
            raise ValueError("Gateway URL and 6-digit pairing code (or sijaj:// invite) are required.")
        if not gw.startswith("http://") and not gw.startswith("https://"):
            gw = f"http://{gw}"

        hw = await asyncio.to_thread(local_runtime.detect_hardware)
        name = display_name.strip() or str(hw.get("hostname") or "SIYAJ-Peer")
        pair_payload = {
            "code": code,
            "hostname": str(hw.get("hostname") or "SIYAJ-Peer"),
            "display_name": name,
            "lan_ip": str(hw.get("lan_ip") or "127.0.0.1"),
            "worker_port": config.PORT,
            "gpu_name": str(hw.get("gpu_name") or "CPU"),
            "gpu_vendor": str(hw.get("gpu_vendor") or "cpu"),
            "backend": str(hw.get("backend") or "cpu"),
            "vram_total_mb": int(hw.get("vram_total_mb") or 0),
            "vram_free_mb": int(hw.get("vram_free_mb") or 0),
            "ram_total_mb": int(hw.get("ram_total_mb") or 0),
            "ram_free_mb": int(hw.get("ram_free_mb") or 0),
            "cpu_percent": float(hw.get("cpu_percent") or 0.0),
            "disk_free_gb": float(hw.get("disk_free_gb") or 0.0),
            "recommended_ngl": int(hw.get("recommended_ngl") or 0),
            "recommended_ctx": int(hw.get("recommended_ctx") or 4096),
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{gw}/api/v1/nodes/pair", json=pair_payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Pairing failed ({resp.status_code}): {resp.text[:220]}")
            data = resp.json()

        await self.disconnect(clear_file=False)
        self.gateway_url = gw
        self.node_id = data["node_id"]
        self.node_token = data["node_token"]
        self.display_name = name
        self.last_error = ""
        self._stop_flag = False
        self._save()
        self.state = "connecting"
        self._task = asyncio.create_task(self._ws_loop())
        await asyncio.sleep(0.3)
        return self.status_dict()

    def restore_if_saved(self) -> None:
        if not self.config_path.exists():
            return
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if data.get("gateway_url") and data.get("node_id") and data.get("node_token"):
                self.gateway_url = str(data["gateway_url"]).rstrip("/")
                self.node_id = str(data["node_id"])
                self.node_token = str(data["node_token"])
                self.display_name = str(data.get("display_name") or "")
                self._stop_flag = False
                self.state = "reconnecting"
                self._task = asyncio.create_task(self._ws_loop())
        except Exception:
            pass

    async def disconnect(self, clear_file: bool = True) -> dict[str, Any]:
        self._stop_flag = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        self.state = "disconnected"
        self.last_error = ""
        if clear_file:
            self.gateway_url = ""
            self.node_id = ""
            self.node_token = ""
            self.display_name = ""
            try:
                self.config_path.unlink(missing_ok=True)
            except OSError:
                pass
        return self.status_dict()

    async def _ws_loop(self) -> None:
        while not self._stop_flag and self.gateway_url and self.node_token:
            ws_url = self._build_ws_url()
            headers = {
                "X-Node-Id": self.node_id,
                "X-Node-Token": self.node_token,
            }
            try:
                async with websockets.connect(
                    ws_url,
                    additional_headers=headers,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=16 * 1024 * 1024,
                ) as ws:
                    self.state = "connected"
                    self.last_error = ""

                    async def _hb_sender() -> None:
                        while not self._stop_flag:
                            hw = await asyncio.to_thread(local_runtime.detect_hardware)
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "heartbeat",
                                        "gpu_name": hw.get("gpu_name"),
                                        "gpu_vendor": hw.get("gpu_vendor"),
                                        "backend": hw.get("backend"),
                                        "vram_total_mb": hw.get("vram_total_mb"),
                                        "vram_free_mb": hw.get("vram_free_mb"),
                                        "ram_total_mb": hw.get("ram_total_mb"),
                                        "ram_free_mb": hw.get("ram_free_mb"),
                                        "cpu_percent": hw.get("cpu_percent"),
                                        "disk_free_gb": hw.get("disk_free_gb"),
                                        "idle_seconds": 999,
                                        "loaded_model": local_runtime.loaded_model if local_runtime.is_llama_running() else "",
                                        "local_models": local_runtime.list_available_local_ggufs(),
                                    },
                                    ensure_ascii=False,
                                )
                            )
                            await asyncio.sleep(3.0)

                    async def _serve_request(req_data: dict[str, Any]) -> None:
                        req_id = str(req_data.get("request_id") or "")
                        messages = req_data.get("messages") or []
                        model_ref = str(req_data.get("model") or "")
                        temperature = float(req_data.get("temperature", 0.2))
                        try:
                            async for chunk in local_runtime.stream_local_completion(
                                messages,
                                model_ref=model_ref,
                                temperature=temperature,
                            ):
                                await ws.send(
                                    json.dumps(
                                        {"type": "chat_chunk", "request_id": req_id, "text": chunk},
                                        ensure_ascii=False,
                                    )
                                )
                            self.jobs_served += 1
                            await ws.send(json.dumps({"type": "chat_done", "request_id": req_id}))
                        except Exception as exc:
                            await ws.send(
                                json.dumps(
                                    {"type": "chat_error", "request_id": req_id, "error": str(exc)[:300]},
                                    ensure_ascii=False,
                                )
                            )

                    hb_task = asyncio.create_task(_hb_sender())
                    try:
                        async for raw in ws:
                            try:
                                msg = json.loads(raw)
                            except json.JSONDecodeError:
                                continue
                            if msg.get("type") == "chat_request":
                                asyncio.create_task(_serve_request(msg))
                    finally:
                        hb_task.cancel()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.state = "reconnecting"
                self.last_error = str(exc)[:220]
                await asyncio.sleep(4.0)

    def status_dict(self) -> dict[str, Any]:
        return {
            "connected": self.state == "connected",
            "state": self.state,
            "gateway_url": self.gateway_url,
            "node_id": self.node_id,
            "display_name": self.display_name,
            "jobs_served": self.jobs_served,
            "last_error": self.last_error,
        }


class RelayHub:
    """Zero-knowledge WebSocket room forwarder (allows Render Free Tier to relay 2 peers)."""

    def __init__(self) -> None:
        self._rooms: dict[str, list[WebSocket]] = {}

    async def join(self, room_code: str, ws: WebSocket) -> None:
        await ws.accept()
        peers = self._rooms.setdefault(room_code, [])
        if len(peers) >= 2:
            await ws.close(code=1008, reason="Relay room is full (max 2 peers).")
            return
        peers.append(ws)
        try:
            while True:
                data = await ws.receive_text()
                for peer in list(self._rooms.get(room_code, [])):
                    if peer is not ws:
                        await peer.send_text(data)
        except Exception:
            pass
        finally:
            if room_code in self._rooms:
                self._rooms[room_code] = [p for p in self._rooms[room_code] if p is not ws]
                if not self._rooms[room_code]:
                    self._rooms.pop(room_code, None)


ws_node_registry = WsNodeRegistry()
peer_client = PeerClientBridge()
relay_hub = RelayHub()
