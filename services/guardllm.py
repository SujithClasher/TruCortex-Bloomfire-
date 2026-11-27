"""GuardLLM PII Shield: 100% deterministic regex Indian PII detection (0 LLM tokens) & zero-PII audit log."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from services.supabase_client import insert_audit_log

# Deterministic Indian PII regex patterns (<2 ms)
PAN_PATTERN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
AADHAAR_PATTERN = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


@dataclass
class GuardResult:
    """Outcome of GuardLLM inspection."""

    allowed: bool
    mode: str  # "Mask" or "Block"
    had_pii: bool
    masked_text: str
    counts: dict[str, int] = field(default_factory=dict)
    total_detected: int = 0
    latency_ms: int = 0
    message: str = ""


def _scan_and_mask(text: str) -> tuple[str, dict[str, int]]:
    """Detect and replace Indian PII tokens in deterministic order."""
    counts: dict[str, int] = {}

    def _sub(pattern: re.Pattern[str], token: str, label: str, s: str) -> str:
        s_new, n = pattern.subn(token, s)
        if n > 0:
            counts[label] = counts.get(label, 0) + n
        return s_new

    cleaned = text
    cleaned = _sub(PAN_PATTERN, "[PAN_MASKED]", "PAN", cleaned)
    cleaned = _sub(AADHAAR_PATTERN, "[AADHAAR_MASKED]", "Aadhaar", cleaned)
    cleaned = _sub(PHONE_PATTERN, "[PHONE_MASKED]", "Phone", cleaned)
    cleaned = _sub(EMAIL_PATTERN, "[EMAIL_MASKED]", "Email", cleaned)
    return cleaned, counts


def check_input(
    text: str,
    mode: str = "Mask",
    user_email: str = "demo@cibil-demo.in",
    user_role: str = "Product",
    log_event: bool = True,
) -> GuardResult:
    """Inspect user input before any AI call.

    - In 'Mask' mode: replaces PII tokens and allows execution with masked_text.
    - In 'Block' mode: rejects the request immediately, never calls the AI API,
      and logs PII_BLOCKED with zero raw PII.
    """
    t0 = time.perf_counter()
    masked_text, counts = _scan_and_mask(text or "")
    total = sum(counts.values())
    had_pii = total > 0
    latency_ms = max(1, int((time.perf_counter() - t0) * 1000))

    normalized_mode = "Block" if mode.lower().startswith("block") else "Mask"

    if had_pii and normalized_mode == "Block":
        summary = ", ".join(f"{k}({v})" for k, v in counts.items())
        if log_event:
            insert_audit_log(
                user_email=user_email,
                user_role=user_role,
                action_type="PII_BLOCKED",
                masked_input=masked_text[:400],
                details=f"Blocked before AI call: {summary}",
                latency_ms=latency_ms,
            )
        return GuardResult(
            allowed=False,
            mode="Block",
            had_pii=True,
            masked_text=masked_text,
            counts=counts,
            total_detected=total,
            latency_ms=latency_ms,
            message=f"Request blocked by GuardLLM: customer PII detected ({summary}). Zero raw PII sent or logged.",
        )

    if had_pii and normalized_mode == "Mask":
        summary = ", ".join(f"{k}({v})" for k, v in counts.items())
        if log_event:
            insert_audit_log(
                user_email=user_email,
                user_role=user_role,
                action_type="PII_MASKED",
                masked_input=masked_text[:400],
                details=f"Masked {total} PII item(s): {summary}",
                latency_ms=latency_ms,
            )
        return GuardResult(
            allowed=True,
            mode="Mask",
            had_pii=True,
            masked_text=masked_text,
            counts=counts,
            total_detected=total,
            latency_ms=latency_ms,
            message=f"GuardLLM masked {total} PII item(s) ({summary}) before sending to AI.",
        )

    return GuardResult(
        allowed=True,
        mode=normalized_mode,
        had_pii=False,
        masked_text=masked_text,
        counts={},
        total_detected=0,
        latency_ms=latency_ms,
        message="",
    )
