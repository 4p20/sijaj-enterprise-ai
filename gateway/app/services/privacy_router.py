from __future__ import annotations

from typing import Any

from gateway.app.models_schema import RouteDecision
from gateway.app.services.linear_scaler import scale_financial_payload
from gateway.app.services.pii_engine import (
    LeakDetectedError,
    RedactionVault,
    assert_no_raw_leaks,
    redact_pii,
)


def estimate_tokens(text: str) -> int:
    """Estimate token count accurately for both English and Arabic text."""
    if not text:
        return 0
    ar_chars = sum(1 for ch in text if "\u0600" <= ch <= "\u06FF")
    other_chars = len(text) - ar_chars
    # Arabic averages ~2.8 chars/token, English ~4.0 chars/token
    est = int((ar_chars / 2.8) + (other_chars / 4.0))
    return max(1, est)


def inspect_sensitivity(text: str, policies: dict[str, Any]) -> tuple[bool, dict[str, int], bool]:
    """Non-destructive dry inspection of sensitivity without leaking values."""
    vault = RedactionVault()
    try:
        masked, vault = redact_pii(text, policies, vault)
        rules = policies.get("pii_rules", {})
        _, scaled_cnt = scale_financial_payload(
            masked, vault, enabled=bool(rules.get("financial_scaling", True))
        )
        counts = vault.summary_counts()
        is_sensitive = vault.total_redactions() > 0
        return is_sensitive, counts, scaled_cnt > 0
    finally:
        vault.wipe()


def decide_route(
    text: str,
    policies: dict[str, Any],
    *,
    routing_mode: str = "auto",
    force_local: bool = False,
    force_cloud: bool = False,
    local_nodes_online: int = 0,
    cloud_provider_ready: bool = False,
) -> RouteDecision:
    """
    Explicit Mode + 3-Path Privacy Decision Tree:
    - routing_mode="local" (or force_local=True): strictly LOCAL_LAN.
    - routing_mode="cloud" (or force_cloud=True):
        * blocked if global_airgap=True or no Cloud provider configured
        * MASKED_CLOUD_PROXY if sensitive (never leaks raw secrets)
        * DIRECT_CLOUD if non-sensitive
    - routing_mode="auto": automatic 3-path privacy policy.
    """
    est_tokens = estimate_tokens(text)
    is_sensitive, pii_counts, scaling_needed = inspect_sensitivity(text, policies)

    global_airgap = bool(policies.get("global_airgap", False))
    allow_direct = bool(policies.get("allow_direct_cloud", True))
    allow_masked = bool(policies.get("allow_masked_cloud_proxy", True))
    threshold = int(policies.get("local_token_threshold", 2500))

    mode = (routing_mode or "auto").lower().strip()
    if mode not in ("auto", "local", "cloud"):
        mode = "auto"
    if mode == "auto":
        if force_local:
            mode = "local"
        elif force_cloud:
            mode = "cloud"

    if global_airgap:
        if mode == "cloud":
            return RouteDecision(
                route_path="BLOCKED",
                reason="global_airgap_blocks_cloud",
                is_sensitive=is_sensitive,
                estimated_tokens=est_tokens,
                pii_counts=pii_counts,
                scaling_needed=scaling_needed,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=cloud_provider_ready,
                details={"threshold": threshold, "global_airgap": True, "airgap_blocked": True, "routing_mode": mode},
            )
        return RouteDecision(
            route_path="LOCAL_LAN",
            reason="global_airgap_enforced",
            is_sensitive=is_sensitive,
            estimated_tokens=est_tokens,
            pii_counts=pii_counts,
            scaling_needed=scaling_needed,
            local_nodes_online=local_nodes_online,
            cloud_provider_ready=cloud_provider_ready,
            details={"threshold": threshold, "global_airgap": True, "routing_mode": mode},
        )

    if mode == "local":
        return RouteDecision(
            route_path="LOCAL_LAN",
            reason="user_force_local",
            is_sensitive=is_sensitive,
            estimated_tokens=est_tokens,
            pii_counts=pii_counts,
            scaling_needed=scaling_needed,
            local_nodes_online=local_nodes_online,
            cloud_provider_ready=cloud_provider_ready,
            details={"threshold": threshold, "global_airgap": False, "routing_mode": mode},
        )

    if mode == "cloud":
        if not cloud_provider_ready:
            return RouteDecision(
                route_path="BLOCKED",
                reason="cloud_provider_not_configured",
                is_sensitive=is_sensitive,
                estimated_tokens=est_tokens,
                pii_counts=pii_counts,
                scaling_needed=scaling_needed,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=False,
                details={"threshold": threshold, "global_airgap": False, "routing_mode": mode},
            )
        if is_sensitive:
            if allow_masked:
                return RouteDecision(
                    route_path="MASKED_CLOUD_PROXY",
                    reason="user_cloud_masked_proxy",
                    is_sensitive=True,
                    estimated_tokens=est_tokens,
                    pii_counts=pii_counts,
                    scaling_needed=scaling_needed,
                    local_nodes_online=local_nodes_online,
                    cloud_provider_ready=True,
                    details={"threshold": threshold, "routing_mode": mode},
                )
            return RouteDecision(
                route_path="BLOCKED",
                reason="masked_cloud_proxy_disabled",
                is_sensitive=True,
                estimated_tokens=est_tokens,
                pii_counts=pii_counts,
                scaling_needed=scaling_needed,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=True,
                details={"threshold": threshold, "routing_mode": mode},
            )
        if allow_direct:
            return RouteDecision(
                route_path="DIRECT_CLOUD",
                reason="user_cloud_direct",
                is_sensitive=False,
                estimated_tokens=est_tokens,
                pii_counts={},
                scaling_needed=False,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=True,
                details={"threshold": threshold, "routing_mode": mode},
            )
        if allow_masked:
            return RouteDecision(
                route_path="MASKED_CLOUD_PROXY",
                reason="user_cloud_masked_fallback",
                is_sensitive=False,
                estimated_tokens=est_tokens,
                pii_counts={},
                scaling_needed=False,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=True,
                details={"threshold": threshold, "routing_mode": mode},
            )
        return RouteDecision(
            route_path="BLOCKED",
            reason="direct_cloud_disabled",
            is_sensitive=False,
            estimated_tokens=est_tokens,
            pii_counts={},
            scaling_needed=False,
            local_nodes_online=local_nodes_online,
            cloud_provider_ready=True,
            details={"threshold": threshold, "routing_mode": mode},
        )

    if not is_sensitive:
        if allow_direct and cloud_provider_ready:
            return RouteDecision(
                route_path="DIRECT_CLOUD",
                reason="non_sensitive_direct_cloud",
                is_sensitive=False,
                estimated_tokens=est_tokens,
                pii_counts={},
                scaling_needed=False,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=cloud_provider_ready,
                details={"threshold": threshold},
            )
        if local_nodes_online > 0:
            return RouteDecision(
                route_path="LOCAL_LAN",
                reason="cloud_disabled_or_unconfigured_fallback_local",
                is_sensitive=False,
                estimated_tokens=est_tokens,
                pii_counts={},
                scaling_needed=False,
                local_nodes_online=local_nodes_online,
                cloud_provider_ready=cloud_provider_ready,
                details={"threshold": threshold},
            )
        return RouteDecision(
            route_path="BLOCKED",
            reason="no_local_workers_and_no_cloud_provider",
            is_sensitive=False,
            estimated_tokens=est_tokens,
            pii_counts={},
            scaling_needed=False,
            local_nodes_online=0,
            cloud_provider_ready=False,
            details={"threshold": threshold},
        )

    # Sensitive payload
    if est_tokens <= threshold and local_nodes_online > 0:
        return RouteDecision(
            route_path="LOCAL_LAN",
            reason="sensitive_within_local_threshold",
            is_sensitive=True,
            estimated_tokens=est_tokens,
            pii_counts=pii_counts,
            scaling_needed=scaling_needed,
            local_nodes_online=local_nodes_online,
            cloud_provider_ready=cloud_provider_ready,
            details={"threshold": threshold},
        )

    if allow_masked and cloud_provider_ready:
        return RouteDecision(
            route_path="MASKED_CLOUD_PROXY",
            reason="sensitive_masked_cloud_proxy",
            is_sensitive=True,
            estimated_tokens=est_tokens,
            pii_counts=pii_counts,
            scaling_needed=scaling_needed,
            local_nodes_online=local_nodes_online,
            cloud_provider_ready=cloud_provider_ready,
            details={"threshold": threshold},
        )

    if local_nodes_online > 0:
        return RouteDecision(
            route_path="LOCAL_LAN",
            reason="masked_cloud_unavailable_queue_local",
            is_sensitive=True,
            estimated_tokens=est_tokens,
            pii_counts=pii_counts,
            scaling_needed=scaling_needed,
            local_nodes_online=local_nodes_online,
            cloud_provider_ready=cloud_provider_ready,
            details={"threshold": threshold},
        )

    return RouteDecision(
        route_path="BLOCKED",
        reason="sensitive_blocked_no_eligible_route",
        is_sensitive=True,
        estimated_tokens=est_tokens,
        pii_counts=pii_counts,
        scaling_needed=scaling_needed,
        local_nodes_online=0,
        cloud_provider_ready=cloud_provider_ready,
        details={"threshold": threshold},
    )


def prepare_masked_payload(
    text: str,
    policies: dict[str, Any],
    *,
    vault: RedactionVault | None = None,
    post_mask_hook=None,
) -> tuple[str, RedactionVault]:
    """
    Apply Saudi PII masking + Financial Linear Scaling + Fail-Closed Leak Gate.
    `post_mask_hook` is an optional test hook for adversarial leak simulation.
    Raises LeakDetectedError if any raw secret appears unmasked.
    """
    vault = vault or RedactionVault()
    masked, vault = redact_pii(text, policies, vault)
    rules = policies.get("pii_rules", {})
    masked, _ = scale_financial_payload(
        masked, vault, enabled=bool(rules.get("financial_scaling", True))
    )
    if post_mask_hook is not None:
        masked = post_mask_hook(masked, vault)
    assert_no_raw_leaks(masked, vault)
    return masked, vault


__all__ = [
    "LeakDetectedError",
    "decide_route",
    "estimate_tokens",
    "inspect_sensitivity",
    "prepare_masked_payload",
]
