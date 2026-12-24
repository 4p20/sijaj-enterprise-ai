from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from gateway.app import config
from gateway.app.db import db_session, utc_now_iso
from gateway.app.models_schema import (
    AuthResponse,
    CreateUserRequest,
    LoginRequest,
    SetupAdminRequest,
    SetupStatusResponse,
    UpdateUserRequest,
    UserPublic,
)
from gateway.app.security import (
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    verify_password,
)
from gateway.app.services.audit import log_audit_event

router = APIRouter(tags=["auth"])


def _row_to_user_public(row: Any) -> UserPublic:
    return UserPublic(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
        last_login_at=row["last_login_at"],
    )


@router.get("/api/v1/auth/status", response_model=SetupStatusResponse)
def auth_status(request: Request) -> SetupStatusResponse:
    with db_session() as conn:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    base = str(request.base_url).rstrip("/")
    return SetupStatusResponse(
        needs_setup=(cnt == 0),
        app_name=config.APP_NAME,
        version=config.APP_VERSION,
        gateway_url=config.get_gateway_public_url(base),
        lan_ip=config.get_lan_ip(),
    )


@router.post("/api/v1/auth/setup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def setup_first_admin(payload: SetupAdminRequest) -> AuthResponse:
    now = utc_now_iso()
    user_id = str(uuid.uuid4())
    pw_hash = hash_password(payload.password)

    with db_session() as conn:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if cnt > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Initial administrator already configured.",
            )
        conn.execute(
            """
            INSERT INTO users (id, username, display_name, password_hash, role, is_active, created_at, last_login_at)
            VALUES (?, ?, ?, ?, 'admin', 1, ?, ?)
            """,
            (user_id, payload.username.strip().lower(), payload.display_name.strip(), pw_hash, now, now),
        )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    log_audit_event(
        action="ADMIN_INITIAL_SETUP",
        user_id=user_id,
        username=row["username"],
        status="ok",
        detail_safe="First-run admin account created",
    )
    token = create_access_token(user_id=user_id, username=row["username"], role="admin")
    return AuthResponse(access_token=token, user=_row_to_user_public(row))


@router.post("/api/v1/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest) -> AuthResponse:
    uname = payload.username.strip().lower()
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
        if not row or not verify_password(payload.password, row["password_hash"]):
            log_audit_event(
                action="AUTH_LOGIN_FAILED",
                username=uname,
                status="error",
                detail_safe="Invalid credentials",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password.",
            )
        if not row["is_active"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is disabled.",
            )
        now = utc_now_iso()
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()

    log_audit_event(
        action="AUTH_LOGIN",
        user_id=row["id"],
        username=row["username"],
        status="ok",
        detail_safe=f"Role={row['role']}",
    )
    token = create_access_token(user_id=row["id"], username=row["username"], role=row["role"])
    return AuthResponse(access_token=token, user=_row_to_user_public(row))


@router.get("/api/v1/auth/me", response_model=UserPublic)
def get_me(user: dict[str, Any] = Depends(get_current_user)) -> UserPublic:
    return _row_to_user_public(user)


@router.get("/api/v1/admin/users", response_model=list[UserPublic])
def list_users(_admin: dict[str, Any] = Depends(require_admin)) -> list[UserPublic]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, username, display_name, role, is_active, created_at, last_login_at FROM users ORDER BY created_at ASC"
        ).fetchall()
    return [_row_to_user_public(r) for r in rows]


@router.post("/api/v1/admin/users", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: CreateUserRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> UserPublic:
    user_id = str(uuid.uuid4())
    uname = payload.username.strip().lower()
    now = utc_now_iso()
    pw_hash = hash_password(payload.password)

    with db_session() as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone()
        if exists:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already exists.")
        conn.execute(
            """
            INSERT INTO users (id, username, display_name, password_hash, role, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (user_id, uname, payload.display_name.strip(), pw_hash, payload.role, now),
        )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    log_audit_event(
        action="USER_CREATED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"Created {uname} ({payload.role})",
    )
    return _row_to_user_public(row)


@router.patch("/api/v1/admin/users/{user_id}", response_model=UserPublic)
def update_user(
    user_id: str,
    payload: UpdateUserRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> UserPublic:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        display_name = payload.display_name.strip() if payload.display_name is not None else row["display_name"]
        role = payload.role if payload.role is not None else row["role"]
        is_active = int(payload.is_active) if payload.is_active is not None else row["is_active"]
        pw_hash = hash_password(payload.password) if payload.password else row["password_hash"]
        conn.execute(
            "UPDATE users SET display_name = ?, role = ?, is_active = ?, password_hash = ? WHERE id = ?",
            (display_name, role, is_active, pw_hash, user_id),
        )
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    log_audit_event(
        action="USER_UPDATED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"Updated user {updated['username']}",
    )
    return _row_to_user_public(updated)


@router.delete("/api/v1/admin/users/{user_id}")
def delete_user(user_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, str]:
    if user_id == admin["id"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete active admin account.")
    with db_session() as conn:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    log_audit_event(
        action="USER_DELETED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"Deleted user id={user_id[:8]}",
    )
    return {"status": "deleted"}
