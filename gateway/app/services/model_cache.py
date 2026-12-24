from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException, Request, status
from fastapi.responses import StreamingResponse

from gateway.app import config
from gateway.app.db import db_session


@dataclass
class DownloadProgress:
    model_id: str
    filename: str
    status: str  # queued | downloading | verifying | completed | error
    downloaded_bytes: int = 0
    total_bytes: int = 0
    percent: float = 0.0
    error: str = ""


_DOWNLOAD_STATE: dict[str, DownloadProgress] = {}


def get_download_progress(model_id: str) -> dict[str, Any] | None:
    st = _DOWNLOAD_STATE.get(model_id)
    if not st:
        return None
    return {
        "model_id": st.model_id,
        "filename": st.filename,
        "status": st.status,
        "downloaded_bytes": st.downloaded_bytes,
        "total_bytes": st.total_bytes,
        "percent": round(st.percent, 1),
        "error": st.error,
    }


def list_all_download_progress() -> dict[str, dict[str, Any]]:
    return {mid: get_download_progress(mid) or {} for mid in list(_DOWNLOAD_STATE.keys())}


def sync_cache_flags() -> None:
    """Reconcile DB is_cached flags against actual GGUF files in MODELS_CACHE_DIR."""
    with db_session() as conn:
        rows = conn.execute("SELECT id, filename FROM models").fetchall()
        for row in rows:
            fpath = config.MODELS_CACHE_DIR / Path(row["filename"]).name
            exists = fpath.exists() and fpath.stat().st_size > 0
            size = fpath.stat().st_size if exists else 0
            if exists:
                conn.execute(
                    "UPDATE models SET is_cached = 1, size_bytes = CASE WHEN size_bytes = 0 THEN ? ELSE size_bytes END WHERE id = ?",
                    (size, row["id"]),
                )
            else:
                conn.execute("UPDATE models SET is_cached = 0 WHERE id = ?", (row["id"],))


async def _download_model_worker(
    model_id: str,
    filename: str,
    url: str,
    expected_sha256: str,
    mmproj_filename: str = "",
    mmproj_url: str = "",
) -> None:
    safe_name = Path(filename).name
    dest = config.MODELS_CACHE_DIR / safe_name
    part = config.MODELS_CACHE_DIR / f"{safe_name}.part"
    prog = DownloadProgress(model_id=model_id, filename=safe_name, status="downloading")
    _DOWNLOAD_STATE[model_id] = prog

    try:
        existing_size = part.stat().st_size if part.exists() else 0
        headers: dict[str, str] = {}
        mode = "wb"
        if existing_size > 0:
            headers["Range"] = f"bytes={existing_size}-"
            mode = "ab"

        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60.0, connect=20.0)) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 416:
                    existing_size = 0
                    mode = "wb"
                elif resp.status_code >= 400:
                    raise RuntimeError(f"Upstream HTTP {resp.status_code} downloading model.")

                content_len = int(resp.headers.get("Content-Length") or 0)
                if resp.status_code == 206:
                    prog.total_bytes = existing_size + content_len
                    prog.downloaded_bytes = existing_size
                else:
                    prog.total_bytes = content_len
                    prog.downloaded_bytes = 0
                    mode = "wb"

                with part.open(mode) as fh:
                    async for chunk in resp.aiter_bytes(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        prog.downloaded_bytes += len(chunk)
                        if prog.total_bytes > 0:
                            prog.percent = min(99.9, (prog.downloaded_bytes / prog.total_bytes) * 100.0)

        prog.status = "verifying"
        sha = hashlib.sha256()
        with part.open("rb") as fh:
            while True:
                buf = fh.read(4 * 1024 * 1024)
                if not buf:
                    break
                sha.update(buf)
        digest = sha.hexdigest()
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            part.unlink(missing_ok=True)
            raise RuntimeError("SHA-256 checksum mismatch for downloaded model.")

        part.replace(dest)

        # Download companion mmproj file for Vision GGUF models
        if mmproj_url and mmproj_filename:
            mm_dest = config.MODELS_CACHE_DIR / Path(mmproj_filename).name
            if not mm_dest.exists():
                mm_part = config.MODELS_CACHE_DIR / f"{Path(mmproj_filename).name}.part"
                async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60.0, connect=20.0)) as client:
                    async with client.stream("GET", mmproj_url) as mm_resp:
                        if mm_resp.status_code < 400:
                            with mm_part.open("wb") as mfh:
                                async for chunk in mm_resp.aiter_bytes(chunk_size=1024 * 1024):
                                    if chunk:
                                        mfh.write(chunk)
                            mm_part.replace(mm_dest)

        final_size = dest.stat().st_size
        with db_session() as conn:
            conn.execute(
                "UPDATE models SET is_cached = 1, size_bytes = ?, sha256 = ? WHERE id = ?",
                (final_size, digest, model_id),
            )
        prog.downloaded_bytes = final_size
        prog.total_bytes = final_size
        prog.percent = 100.0
        prog.status = "completed"
    except Exception as exc:
        prog.status = "error"
        prog.error = str(exc)[:250]


def start_model_download(model_id: str) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM models WHERE id = ?", (model_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")

    cur = _DOWNLOAD_STATE.get(model_id)
    if cur and cur.status in ("downloading", "verifying"):
        return get_download_progress(model_id) or {}

    row_keys = set(row.keys())
    asyncio.create_task(
        _download_model_worker(
            model_id=row["id"],
            filename=row["filename"],
            url=row["download_url"],
            expected_sha256=row["sha256"] or "",
            mmproj_filename=(row["mmproj_filename"] or "") if "mmproj_filename" in row_keys else "",
            mmproj_url=(row["mmproj_url"] or "") if "mmproj_url" in row_keys else "",
        )
    )
    return {
        "model_id": row["id"],
        "filename": row["filename"],
        "status": "downloading",
        "downloaded_bytes": 0,
        "total_bytes": int(row["size_bytes"] or 0),
        "percent": 0.0,
        "error": "",
    }


def serve_cached_model_range(filename: str, request: Request) -> StreamingResponse:
    """Serve cached GGUF files over LAN with HTTP Range support for resumable worker sync."""
    safe_name = Path(filename).name
    if safe_name != filename or ".." in filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid filename.")

    file_path = config.MODELS_CACHE_DIR / safe_name
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not cached on Gateway.")

    file_size = file_path.stat().st_size
    range_header = request.headers.get("range")
    start = 0
    end = file_size - 1
    status_code = 200

    if range_header:
        m = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
        if not m:
            raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, detail="Invalid Range.")
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else file_size - 1
        if start >= file_size or end >= file_size or start > end:
            raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, detail="Range out of bounds.")
        status_code = 206

    chunk_total = end - start + 1

    def _file_iterator():
        with file_path.open("rb") as fh:
            fh.seek(start)
            remaining = chunk_total
            while remaining > 0:
                data = fh.read(min(1024 * 1024, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(chunk_total),
        "Content-Disposition": f'attachment; filename="{safe_name}"',
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    return StreamingResponse(
        _file_iterator(),
        status_code=status_code,
        media_type="application/octet-stream",
        headers=headers,
    )
