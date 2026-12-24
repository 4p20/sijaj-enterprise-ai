from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response

from gateway.app import config
from gateway.app.services.worker_packager import (
    build_full_app_zip_bytes,
    build_worker_zip_bytes,
    render_setup_worker_ps1,
)

router = APIRouter(prefix="/download", tags=["downloads"])


@router.get("/app.zip")
def download_full_app_zip() -> Response:
    data = build_full_app_zip_bytes()
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="SIYAJ-Windows.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/worker.zip")
def download_worker_zip(
    request: Request,
    code: str = Query(default="", max_length=12),
    gateway_url: str = Query(default="", max_length=300),
) -> Response:
    gw = gateway_url.strip() or config.get_gateway_public_url(str(request.base_url))
    data = build_worker_zip_bytes(gateway_url=gw, pair_code=code.strip())
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="sijaj-worker.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/setup-worker.ps1")
def download_setup_worker_ps1(
    request: Request,
    code: str = Query(default="", max_length=12),
    gateway_url: str = Query(default="", max_length=300),
) -> Response:
    gw = gateway_url.strip() or config.get_gateway_public_url(str(request.base_url))
    script = render_setup_worker_ps1(gateway_url=gw, pair_code=code.strip())
    return Response(
        content=script,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="setup-worker.ps1"',
            "Cache-Control": "no-store",
        },
    )
