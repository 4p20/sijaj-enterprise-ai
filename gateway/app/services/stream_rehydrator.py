from __future__ import annotations

import re

from gateway.app.services.linear_scaler import format_unscaled_amount
from gateway.app.services.pii_engine import RedactionVault

_MAX_TAG_LEN = 48
_AMT_TAG_RE = re.compile(r"^\[AMT:\s*([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)\s*\]$")
_ENTITY_TAG_RE = re.compile(r"^\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|TERM|PERSON)_\d+\]$")


class StreamRehydrator:
    """
    Stateful rolling-buffer SSE rehydrator.
    Reconstructs entity tokens ([ORG_1], [IBAN_1], ...) and scaled financial tags ([AMT:123.45])
    even when tokens are split across arbitrary 1-character SSE chunks, while streaming normal
    Markdown brackets without stalling.
    """

    def __init__(self, vault: RedactionVault) -> None:
        self.vault = vault
        self._buf: str = ""

    def _resolve_tag(self, tag: str) -> str:
        # Exact vault entity tag
        if tag in self.vault.token_to_raw:
            return self.vault.token_to_raw[tag]

        # Financial [AMT:...] tag
        m = _AMT_TAG_RE.match(tag)
        if m and self.vault.k_factor and self.vault.k_factor > 0:
            raw_num = m.group(1).replace(",", "")
            try:
                scaled_val = float(raw_num)
                restored = scaled_val / self.vault.k_factor
                return format_unscaled_amount(restored)
            except ValueError:
                return tag

        return tag

    def _could_be_tag_prefix(self, candidate: str) -> bool:
        """Fast check whether a partial '[' buffer could still complete into a SIYAJ tag."""
        if not candidate.startswith("["):
            return False
        if len(candidate) == 1:
            return True
        if "\n" in candidate or "\r" in candidate:
            return False
        inner = candidate[1:]
        valid_prefixes = ("AMT:", "ID_", "IBAN_", "VAT_", "CR_", "PHONE_", "EMAIL_", "ORG_", "TERM_", "PERSON_")
        for pref in valid_prefixes:
            if pref.startswith(inner) or inner.startswith(pref):
                return True
        return False

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        emitted: list[str] = []

        while self._buf:
            idx = self._buf.find("[")
            if idx == -1:
                emitted.append(self._buf)
                self._buf = ""
                break

            if idx > 0:
                emitted.append(self._buf[:idx])
                self._buf = self._buf[idx:]

            # Now self._buf starts with '['
            close_idx = self._buf.find("]")
            next_open = self._buf.find("[", 1)
            newline_idx = self._buf.find("\n")

            # If a newline or second '[' appears before ']', this '[' cannot be a SIYAJ tag
            earliest_break = -1
            for pos in (next_open, newline_idx):
                if pos != -1 and (earliest_break == -1 or pos < earliest_break):
                    earliest_break = pos

            if earliest_break != -1 and (close_idx == -1 or earliest_break < close_idx):
                emitted.append(self._buf[:earliest_break])
                self._buf = self._buf[earliest_break:]
                continue

            if close_idx != -1:
                if close_idx + 1 <= _MAX_TAG_LEN:
                    tag = self._buf[: close_idx + 1]
                    if tag in self.vault.token_to_raw or _AMT_TAG_RE.match(tag) or _ENTITY_TAG_RE.match(tag):
                        emitted.append(self._resolve_tag(tag))
                    else:
                        emitted.append(tag)
                    self._buf = self._buf[close_idx + 1 :]
                    continue
                else:
                    # Too long to be a SIYAJ tag — emit leading '[' and continue scanning
                    emitted.append(self._buf[0])
                    self._buf = self._buf[1:]
                    continue

            # No ']' yet: check if buffer still matches a valid SIYAJ tag prefix within max length
            if len(self._buf) > _MAX_TAG_LEN or not self._could_be_tag_prefix(self._buf):
                emitted.append(self._buf[0])
                self._buf = self._buf[1:]
                continue

            # Wait for more chunks to complete the potential tag
            break

        return "".join(emitted)

    def flush(self) -> str:
        if not self._buf:
            return ""
        remaining = self._buf
        self._buf = ""
        # Resolve in case a complete tag was sitting in buffer
        if remaining.startswith("[") and remaining.endswith("]"):
            return self._resolve_tag(remaining)
        return remaining


def rehydrate_full_text(text: str, vault: RedactionVault) -> str:
    rehydrator = StreamRehydrator(vault)
    return rehydrator.feed(text) + rehydrator.flush()
