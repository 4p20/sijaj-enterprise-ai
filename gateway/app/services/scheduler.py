from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

from gateway.app import config
from gateway.app.db import db_session, load_all_policies, utc_now_iso
from gateway.app.security import decrypt_secret
from gateway.app.services.local_runtime import SELF_NODE_ID, local_runtime
from gateway.app.services.peer_bridge import ws_node_registry


def _parse_iso(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def score_node(
    node: dict[str, Any],
    *,
    requested_model: str = "",
    idle_threshold_seconds: int = 60,
    ram_reserve_mb: int = 4096,
    min_model_ram_mb: int = 0,
) -> float | None:
    """
    Idle-first weighted LAN node scoring.
    Returns None if the node is ineligible (offline, drained, or insufficient memory headroom).
    """
    if node.get("status") == "offline" or node.get("is_drained"):
        return None

    ram_free = int(node.get("ram_free_mb") or 0)
    vram_free = int(node.get("vram_free_mb") or 0)
    vram_total = int(node.get("vram_total_mb") or 0)

    # Check memory headroom when model is not already loaded
    loaded_model = (node.get("loaded_model") or "").strip()
    already_loaded = bool(requested_model and loaded_model == requested_model)
    if not already_loaded and min_model_ram_mb > 0:
        usable_mem = max(0, ram_free - ram_reserve_mb) + max(0, vram_free - 768)
        if usable_mem < min_model_ram_mb * 0.7:
            return None

    idle_sec = int(node.get("idle_seconds") or 0)
    active_jobs = int(node.get("active_jobs") or 0)
    tps_avg = float(node.get("tokens_per_sec_avg") or 0.0)
    cpu_pct = float(node.get("cpu_percent") or 0.0)

    score = 0.0
    # Strongly route work from busy laptops to idle laptops
    score += 100.0 if idle_sec >= idle_threshold_seconds else 15.0
    if already_loaded:
        score += 40.0
    if active_jobs == 0:
        score += 35.0
    else:
        score += max(0.0, 25.0 - active_jobs * 15.0)
    score += min(30.0, vram_total / 512.0)
    score += min(20.0, ram_free / 2048.0)
    score += min(15.0, tps_avg * 0.5)
    score -= cpu_pct * 0.4
    return round(score, 3)


@dataclass
class QueuedJob:
    job_id: str
    requested_model: str
    enqueued_at: float = field(default_factory=time.time)
    event: asyncio.Event = field(default_factory=asyncio.Event)
    assigned_node: dict[str, Any] | None = None
    cancelled: bool = False


class ClusterScheduler:
    """
    Thread-safe + asyncio-friendly distributed LAN worker scheduler.
    - Tracks live heartbeats (3s interval, >12s offline timeout)
    - Atomically increments/decrements active_jobs on dispatch/release
    - Provides fair async queue with queue_position updates when all nodes are saturated
    """

    def __init__(self, max_jobs_per_node: int = 2) -> None:
        self._lock = threading.RLock()
        self._queue: list[QueuedJob] = []
        self.max_jobs_per_node = max_jobs_per_node

    def refresh_stale_nodes(self) -> int:
        """Mark nodes whose last_heartbeat_at > NODE_OFFLINE_TIMEOUT_SECONDS as offline."""
        now_ts = time.time()
        ws_alive = ws_node_registry.connected_ids()
        marked = 0
        with self._lock:
            with db_session() as conn:
                rows = conn.execute(
                    "SELECT id, last_heartbeat_at, status, transport FROM nodes WHERE status != 'offline'"
                ).fetchall()
                for row in rows:
                    nid = row["id"]
                    if nid == SELF_NODE_ID and local_runtime.is_enabled:
                        continue
                    if nid in ws_alive:
                        continue
                    age = now_ts - _parse_iso(row["last_heartbeat_at"])
                    if age > config.NODE_OFFLINE_TIMEOUT_SECONDS:
                        conn.execute(
                            "UPDATE nodes SET status = 'offline', active_jobs = 0 WHERE id = ?",
                            (nid,),
                        )
                        marked += 1
        return marked

    def list_nodes(self) -> list[dict[str, Any]]:
        self.refresh_stale_nodes()
        with db_session() as conn:
            policies = load_all_policies(conn)
            rows = conn.execute("SELECT * FROM nodes ORDER BY created_at ASC").fetchall()
        idle_thresh = int(policies.get("idle_threshold_seconds", 60))
        ram_reserve = int(policies.get("ram_reserve_mb", 4096))
        result = []
        for row in rows:
            item = dict(row)
            item.pop("token_hash", None)
            item.pop("token_encrypted", None)
            item["is_drained"] = bool(item.get("is_drained", 0))
            item["score"] = score_node(
                item,
                idle_threshold_seconds=idle_thresh,
                ram_reserve_mb=ram_reserve,
            )
            result.append(item)
        return result

    def count_online_nodes(self) -> int:
        self.refresh_stale_nodes()
        with db_session() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM nodes WHERE status != 'offline' AND is_drained = 0"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def queue_depth(self) -> int:
        with self._lock:
            return len(self._queue)

    def select_and_reserve_node(
        self,
        *,
        requested_model: str = "",
        exclude_node_ids: set[str] | None = None,
        min_model_ram_mb: int = 0,
        preferred_node_id: str | None = None,
    ) -> dict[str, Any] | None:
        """
        Atomically pick the highest-scoring eligible online node and increment active_jobs.
        Honors preferred_node_id if specified, online, and not drained.
        """
        self.refresh_stale_nodes()
        exclude = exclude_node_ids or set()
        with self._lock:
            with db_session() as conn:
                policies = load_all_policies(conn)
                idle_thresh = int(policies.get("idle_threshold_seconds", 60))
                ram_reserve = int(policies.get("ram_reserve_mb", 4096))
                rows = conn.execute(
                    "SELECT * FROM nodes WHERE status != 'offline' AND is_drained = 0"
                ).fetchall()

                # Honor explicit user-picked device (This PC / Friend's PC) when available
                if preferred_node_id and preferred_node_id not in exclude:
                    pref_row = next((r for r in rows if r["id"] == preferred_node_id), None)
                    if pref_row is not None and int(pref_row["active_jobs"] or 0) < self.max_jobs_per_node:
                        best_node = dict(pref_row)
                        new_jobs = int(best_node["active_jobs"]) + 1
                        conn.execute(
                            "UPDATE nodes SET active_jobs = ?, status = 'inferring' WHERE id = ?",
                            (new_jobs, best_node["id"]),
                        )
                        best_node["active_jobs"] = new_jobs
                        best_node["status"] = "inferring"
                        best_node["score"] = 999.0
                        return best_node

                scored: list[tuple[float, dict[str, Any]]] = []
                for row in rows:
                    node = dict(row)
                    if node["id"] in exclude:
                        continue
                    if int(node.get("active_jobs") or 0) >= self.max_jobs_per_node:
                        continue
                    sc = score_node(
                        node,
                        requested_model=requested_model,
                        idle_threshold_seconds=idle_thresh,
                        ram_reserve_mb=ram_reserve,
                        min_model_ram_mb=min_model_ram_mb,
                    )
                    if sc is not None:
                        scored.append((sc, node))

                if not scored:
                    return None

                scored.sort(key=lambda pair: (pair[0], -int(pair[1]["active_jobs"])), reverse=True)
                best_score, best_node = scored[0]
                new_jobs = int(best_node["active_jobs"]) + 1
                conn.execute(
                    "UPDATE nodes SET active_jobs = ?, status = 'inferring' WHERE id = ?",
                    (new_jobs, best_node["id"]),
                )
                best_node["active_jobs"] = new_jobs
                best_node["status"] = "inferring"
                best_node["score"] = best_score
                return best_node

    def release_node(
        self,
        node_id: str,
        *,
        latency_ms: int | None = None,
        tokens_per_sec: float | None = None,
        loaded_model: str | None = None,
    ) -> None:
        with self._lock:
            with db_session() as conn:
                row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
                if not row:
                    return
                active = max(0, int(row["active_jobs"]) - 1)
                new_status = row["status"]
                if row["is_drained"]:
                    new_status = "drained"
                elif row["status"] != "offline" and active == 0:
                    new_status = "idle_ready" if int(row["idle_seconds"]) >= 60 else "busy_user"

                prev_tps = float(row["tokens_per_sec_avg"] or 0.0)
                if tokens_per_sec and tokens_per_sec > 0:
                    new_tps = tokens_per_sec if prev_tps <= 0 else (0.7 * prev_tps + 0.3 * tokens_per_sec)
                else:
                    new_tps = prev_tps

                prev_lat = float(row["ewma_latency_ms"] or 0.0)
                if latency_ms and latency_ms > 0:
                    new_lat = float(latency_ms) if prev_lat <= 0 else (0.7 * prev_lat + 0.3 * float(latency_ms))
                else:
                    new_lat = prev_lat

                model_val = loaded_model if loaded_model else row["loaded_model"]
                conn.execute(
                    """
                    UPDATE nodes
                    SET active_jobs = ?, status = ?, tokens_per_sec_avg = ?,
                        ewma_latency_ms = ?, loaded_model = ?
                    WHERE id = ?
                    """,
                    (active, new_status, round(new_tps, 2), round(new_lat, 1), model_val, node_id),
                )
            self._wake_next_queued()

    def _wake_next_queued(self) -> None:
        with self._lock:
            remaining: list[QueuedJob] = []
            for job in self._queue:
                if job.cancelled:
                    continue
                node = self.select_and_reserve_node(requested_model=job.requested_model)
                if node is not None:
                    job.assigned_node = node
                    job.event.set()
                else:
                    remaining.append(job)
            self._queue = remaining

    async def acquire_node_with_queue(
        self,
        *,
        requested_model: str = "",
        exclude_node_ids: set[str] | None = None,
        preferred_node_id: str | None = None,
        timeout_seconds: float = 90.0,
        on_queue_position=None,
    ) -> dict[str, Any] | None:
        """Reserve a node immediately, or enter fair FIFO queue with position notifications."""
        node = self.select_and_reserve_node(
            requested_model=requested_model,
            exclude_node_ids=exclude_node_ids,
            preferred_node_id=preferred_node_id,
        )
        if node is not None:
            return node

        if self.count_online_nodes() == 0:
            return None

        job = QueuedJob(job_id=str(uuid.uuid4()), requested_model=requested_model)
        with self._lock:
            self._queue.append(job)
            pos = len(self._queue)

        if on_queue_position:
            await on_queue_position(pos)

        deadline = time.time() + timeout_seconds
        try:
            while time.time() < deadline:
                try:
                    await asyncio.wait_for(job.event.wait(), timeout=2.0)
                    if job.assigned_node is not None:
                        return job.assigned_node
                except asyncio.TimeoutError:
                    # Periodically try direct acquisition in case a new node came online
                    direct = self.select_and_reserve_node(
                        requested_model=requested_model,
                        exclude_node_ids=exclude_node_ids,
                        preferred_node_id=preferred_node_id,
                    )
                    if direct is not None:
                        job.cancelled = True
                        return direct
                    with self._lock:
                        try:
                            cur_pos = self._queue.index(job) + 1
                        except ValueError:
                            cur_pos = 0
                    if cur_pos > 0 and on_queue_position:
                        await on_queue_position(cur_pos)
            return None
        finally:
            job.cancelled = True
            with self._lock:
                self._queue = [j for j in self._queue if j.job_id != job.job_id]


scheduler = ClusterScheduler()


def _get_node_auth_headers(node: dict[str, Any]) -> dict[str, str]:
    enc = node.get("token_encrypted") or ""
    raw_token = decrypt_secret(enc) if enc else ""
    return {
        "X-Node-Id": node["id"],
        "X-Node-Token": raw_token,
        "Content-Type": "application/json",
    }


async def call_worker_control(node: dict[str, Any], path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"http://{node['lan_ip']}:{node['worker_port']}{path}"
    headers = _get_node_auth_headers(node)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
        resp = await client.post(url, headers=headers, json=payload or {})
        if resp.status_code >= 400:
            raise RuntimeError(f"Worker {node['display_name']} rejected {path} ({resp.status_code}): {resp.text[:200]}")
        return resp.json()


async def stream_worker_completion(
    node: dict[str, Any],
    messages: list[dict[str, str]],
    *,
    model_filename: str = "",
    temperature: float = 0.2,
    timeout_seconds: float = 180.0,
    on_status: Callable[[str, str], Awaitable[None]] | None = None,
) -> AsyncIterator[str]:
    """Stream SSE token chunks from local runtime, WebSocket peer, or HTTP LAN worker node."""
    transport = node.get("transport") or "http"
    if transport == "local" or node.get("id") == SELF_NODE_ID:
        async for chunk in local_runtime.stream_local_completion(
            messages,
            model_ref=model_filename,
            temperature=temperature,
            on_status=on_status,
        ):
            yield chunk
        return

    if transport == "ws" or ws_node_registry.is_connected(node["id"]):
        async for chunk in ws_node_registry.stream_ws_node_completion(
            node["id"],
            messages,
            model_filename=model_filename,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
        ):
            yield chunk
        return

    url = f"http://{node['lan_ip']}:{node['worker_port']}/worker/chat/completions"
    headers = _get_node_auth_headers(node)
    payload = {
        "model": model_filename or node.get("loaded_model") or "",
        "messages": messages,
        "temperature": temperature,
        "repeat_penalty": 1.12,
        "repeat_last_n": 128,
        "max_tokens": 3072,
        "chat_template_kwargs": {"enable_thinking": False},
        "stream": True,
    }
    emitted = 0
    reasoning_buf: list[str] = []
    notified_thinking = False
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=8.0)) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                raise RuntimeError(
                    f"Worker {node['display_name']} inference error ({resp.status_code}): {body.decode('utf-8', 'replace')[:250]}"
                )
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = data.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        emitted += 1
                        yield content
                    else:
                        r_chunk = delta.get("reasoning_content")
                        if r_chunk:
                            reasoning_buf.append(r_chunk)
                            if not notified_thinking and on_status is not None:
                                notified_thinking = True
                                await on_status("thinking", "Worker model is reasoning...")
    if emitted == 0 and reasoning_buf:
        fallback_text = "".join(reasoning_buf).strip()
        if fallback_text:
            yield fallback_text
