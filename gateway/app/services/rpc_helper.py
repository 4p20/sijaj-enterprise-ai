from __future__ import annotations

from typing import Any


def generate_rpc_commands(
    nodes: list[dict[str, Any]],
    *,
    model_filename: str,
    ctx_size: int = 8192,
    port: int = 18080,
    rpc_port: int = 50052,
) -> dict[str, Any]:
    """
    Generate Windows PowerShell commands for experimental llama.cpp RPC memory pooling
    across selected idle LAN nodes so large models can span multiple laptops.
    """
    if not nodes:
        return {
            "primary_node": None,
            "rpc_workers": [],
            "coordinator_command": "",
            "worker_commands": [],
            "combined_vram_mb": 0,
            "combined_ram_mb": 0,
        }

    # Pick node with highest VRAM (then RAM) as coordinator
    ordered = sorted(
        nodes,
        key=lambda n: (int(n.get("vram_total_mb") or 0), int(n.get("ram_free_mb") or 0)),
        reverse=True,
    )
    primary = ordered[0]
    peers = ordered[1:]

    worker_commands = []
    rpc_endpoints = []
    for peer in peers:
        ip = peer["lan_ip"]
        rpc_endpoints.append(f"{ip}:{rpc_port}")
        worker_commands.append(
            {
                "node_id": peer["id"],
                "display_name": peer["display_name"],
                "lan_ip": ip,
                "command": f'.\\worker\\bin\\rpc-server.exe -H {ip} -p {rpc_port}',
            }
        )

    rpc_flag = f' --rpc "{",".join(rpc_endpoints)}"' if rpc_endpoints else ""
    coord_cmd = (
        f'.\\worker\\bin\\llama-server.exe -m ".\\models\\{model_filename}" '
        f"--host 127.0.0.1 --port {port} -c {ctx_size} -ngl 99{rpc_flag}"
    )

    return {
        "primary_node": {
            "node_id": primary["id"],
            "display_name": primary["display_name"],
            "lan_ip": primary["lan_ip"],
        },
        "rpc_workers": [
            {"node_id": p["id"], "display_name": p["display_name"], "lan_ip": p["lan_ip"]}
            for p in peers
        ],
        "worker_commands": worker_commands,
        "coordinator_command": coord_cmd,
        "combined_vram_mb": sum(int(n.get("vram_total_mb") or 0) for n in ordered),
        "combined_ram_mb": sum(int(n.get("ram_total_mb") or 0) for n in ordered),
    }
