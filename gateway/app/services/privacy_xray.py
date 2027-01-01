from __future__ import annotations

import re
from typing import Any

from gateway.app.services.pii_engine import RedactionVault
from gateway.app.services.privacy_router import prepare_masked_payload

_CATEGORY_MAP = {
    "IBAN": "IBAN",
    "CR": "CR",
    "VAT": "VAT",
    "PHONE": "PHONE",
    "EMAIL": "EMAIL",
    "ID": "NATIONAL_ID",
    "PERSON": "NAME",
    "ORG": "ORG",
    "TERM": "CUSTOM_TERM",
    "AMT_SCALED": "SCALED_AMOUNT",
}

_CANONICAL_KEYS = (
    "IBAN",
    "CR",
    "VAT",
    "PHONE",
    "EMAIL",
    "NATIONAL_ID",
    "NAME",
    "ORG",
    "CUSTOM_TERM",
    "SCALED_AMOUNT",
)

_TOKEN_TAG_RE = re.compile(r"\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|TERM|PERSON)_\d+\]|\[AMT:[^\]]+\]")


def map_canonical_counts(summary_counts: dict[str, int]) -> dict[str, int]:
    """Map internal vault counts to canonical Privacy X-Ray entity types."""
    out = {k: 0 for k in _CANONICAL_KEYS}
    for raw_k, cnt in (summary_counts or {}).items():
        if not isinstance(cnt, (int, float)) or cnt <= 0:
            continue
        mapped = _CATEGORY_MAP.get(raw_k, raw_k)
        out[mapped] = out.get(mapped, 0) + int(cnt)
    return out


def _build_line_diffs(raw_text: str, masked_text: str, max_segments: int = 80) -> list[dict[str, Any]]:
    orig_lines = (raw_text or "").splitlines()
    mask_lines = (masked_text or "").splitlines()
    limit = max(len(orig_lines), len(mask_lines))
    segments: list[dict[str, Any]] = []
    for idx in range(limit):
        before = orig_lines[idx] if idx < len(orig_lines) else ""
        after = mask_lines[idx] if idx < len(mask_lines) else ""
        if before != after:
            tokens = _TOKEN_TAG_RE.findall(after)
            segments.append(
                {
                    "line_num": idx + 1,
                    "before": before[:600],
                    "after": after[:600],
                    "tokens_replaced": tokens[:20],
                }
            )
            if len(segments) >= max_segments:
                break
    return segments


def build_privacy_xray(
    raw_text: str,
    policies: dict[str, Any],
    *,
    vault: RedactionVault | None = None,
    max_preview_chars: int = 16000,
) -> tuple[str, RedactionVault, dict[str, Any]]:
    """
    Wrap SIYAJ's Privacy Proxy (PII masking + financial linear scaling + fail-closed leak gate)
    to emit an inspectable Before/After X-Ray Diff without ever exposing k_factor.
    """
    masked_text, vault = prepare_masked_payload(raw_text, policies, vault=vault)
    raw_counts = vault.summary_counts()
    canonical = map_canonical_counts(raw_counts)
    total_masked = sum(canonical.values())
    diff_segments = _build_line_diffs(raw_text, masked_text)

    xray = {
        "entities_by_type": canonical,
        "entities_raw_keys": raw_counts,
        "total_entities_masked": total_masked,
        "scaling_applied": bool(vault.scaling_applied),
        "original_bytes": len((raw_text or "").encode("utf-8")),
        "masked_bytes": len((masked_text or "").encode("utf-8")),
        "original_chars": len(raw_text or ""),
        "masked_chars": len(masked_text or ""),
        "outbound_leakage": 0,
        "diff_segments": diff_segments,
        "masked_preview": (masked_text or "")[:max_preview_chars],
        # Strictly in-memory preview; audit_replay Fernet-encrypts before SQLite write
        "original_preview": (raw_text or "")[:max_preview_chars],
    }
    return masked_text, vault, xray
