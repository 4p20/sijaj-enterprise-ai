from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

_TMP_DIR = Path(tempfile.mkdtemp(prefix="sijaj_route_"))
os.environ["SIYAJ_DATA_DIR"] = str(_TMP_DIR)
os.environ["SIYAJ_DB_PATH"] = str(_TMP_DIR / "route_test.db")
os.environ["SIYAJ_DISABLE_LOCAL_SELF"] = "1"

from gateway.app.db import DEFAULT_POLICIES, init_db  # noqa: E402
from gateway.app.main import app  # noqa: E402
from gateway.app.services.privacy_router import decide_route  # noqa: E402


def test_routing_mode_auto_local_cloud_and_guardrails():
    pol = dict(DEFAULT_POLICIES)
    sensitive = "رقم الهوية 1084729361 وعقد بقيمة 4,000,000 SAR"
    clean = "اشرح الفرق بين الشحن البحري والجوي"

    # Auto mode: sensitive + within threshold + local online -> LOCAL_LAN
    assert decide_route(sensitive, pol, routing_mode="auto", local_nodes_online=1, cloud_provider_ready=True).route_path == "LOCAL_LAN"
    # Local mode: always LOCAL_LAN
    assert decide_route(clean, pol, routing_mode="local", local_nodes_online=1, cloud_provider_ready=True).route_path == "LOCAL_LAN"
    # Cloud mode + sensitive -> MUST use MASKED_CLOUD_PROXY
    assert decide_route(sensitive, pol, routing_mode="cloud", local_nodes_online=1, cloud_provider_ready=True).route_path == "MASKED_CLOUD_PROXY"
    # Cloud mode + clean -> DIRECT_CLOUD
    assert decide_route(clean, pol, routing_mode="cloud", local_nodes_online=1, cloud_provider_ready=True).route_path == "DIRECT_CLOUD"

    # Guardrail 1: Air-gap enabled blocks explicit Cloud mode cleanly
    airgap_pol = dict(DEFAULT_POLICIES, global_airgap=True)
    dec_ag = decide_route(clean, airgap_pol, routing_mode="cloud", local_nodes_online=1, cloud_provider_ready=True)
    assert dec_ag.route_path == "BLOCKED"
    assert dec_ag.reason == "global_airgap_blocks_cloud"

    # Guardrail 2: No Cloud provider blocks explicit Cloud mode cleanly
    dec_nc = decide_route(clean, pol, routing_mode="cloud", local_nodes_online=1, cloud_provider_ready=False)
    assert dec_nc.route_path == "BLOCKED"
    assert dec_nc.reason == "cloud_provider_not_configured"


def test_first_message_in_new_conversation_api_flow():
    db_file = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (db_file, Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(db_file)

    with TestClient(app) as client:
        setup = client.post(
            "/api/v1/auth/setup",
            json={"username": "firstmsg", "display_name": "First Msg", "password": "StrongPassword123!"},
        )
        assert setup.status_code == 201
        hdr = {"Authorization": f"Bearer {setup.json()['access_token']}"}

        # Create brand-new conversation & send first message immediately (cloud disabled -> clean blocked reply)
        conv = client.post("/api/v1/chat/conversations", headers=hdr, json={"title": "First"})
        assert conv.status_code == 201
        conv_id = conv.json()["id"]

        resp = client.post(
            "/api/v1/chat/send",
            headers=hdr,
            json={"conversation_id": conv_id, "content": "Hello SIYAJ", "routing_mode": "cloud"},
        )
        assert resp.status_code == 200
        assert "event: meta" in resp.text
        assert "event: delta" in resp.text
        assert "event: done" in resp.text
        assert "No enabled Cloud AI provider" in resp.text

        msgs = client.get(f"/api/v1/chat/conversations/{conv_id}/messages", headers=hdr).json()
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[1]["role"] == "assistant"
