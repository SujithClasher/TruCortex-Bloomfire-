"""Groq AI Brain Adapter for Bloomfire Synapse AI + TruCortex.

Supports low-latency Groq fast/primary inference, streaming answers, strict KB
grounding, follow-up query rewriting, Impact Radar conflict diffs, and SchemaLens SQL.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from typing import Any

from services.supabase_client import get_secret

# Provider model mappings (ordered by preference; filtered dynamically against live Groq models)
GROQ_FAST_CANDIDATES = (
    "llama-3.1-8b-instant",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
)
GROQ_PRIMARY_CANDIDATES = (
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "qwen/qwen3-32b",
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
)

_RESOLVED_GROQ_MODELS: dict[str, list[str]] = {}
_AVAILABLE_GROQ_SET: set[str] | None = None

_OBVIOUS_TRIVIA_RE = re.compile(
    r"\b(?:"
    r"recipe|recipes|pasta|pizza|biryani|cook|cooking|bake|baking|ingredient|cafeteria|menu|"
    r"cricket|football|soccer|ipl|world\s+cup|tennis|basketball|match\s+score|"
    r"movie|movies|film|cinema|netflix|actor|actress|celebrity|gossip|bollywood|hollywood|"
    r"song|songs|lyrics|music|album|poem|poetry|haiku|story|stories|joke|jokes|riddle|"
    r"horoscope|zodiac|astrology|weather\s+forecast|vacation|holiday\s+trip"
    r")\b",
    re.IGNORECASE,
)

REFUSAL_MESSAGE = (
    "No approved document in your access scope answers this question. "
    "Please verify with the document owner."
)
OFF_TOPIC_REFUSAL_MESSAGE = (
    "I'm scoped to your uploaded Knowledge Base documents as well as financial, credit bureau, "
    "banking, RBI guidelines, and analytics questions."
)
UNRECOGNIZED_TERM_MESSAGE = (
    "No uploaded Knowledge Base document or recognized TransUnion CIBIL, RBI, or banking standard "
    "matches this query. Please verify the exact product or term name with the document owner."
)
KB_GATE_REFUSAL_MESSAGE = OFF_TOPIC_REFUSAL_MESSAGE
GREETING_RESPONSE = (
    "Welcome to **TruCortex + Bloomfire**. Upload your documents in **Governance & Audit** or ask a question right here:\n"
    "- **Internal Knowledge Base:** Ask about any policy, product deck, or specification you uploaded.\n"
    "- **Financial & Bureau Intelligence:** Ask general questions like *\"What is MFI Score?\"* or *\"Compare SHG vs JLG in MFI lending.\"*"
)

_GREETING_RE = re.compile(
    r"^(?:hi|hello|hey|help|hi there|hello there|hey there|good morning|good afternoon|good evening|what can you do)[!.\s?]*$",
    re.IGNORECASE,
)

_FOLLOWUP_RE = re.compile(
    r"\b(?:it|its|that|this|they|them|those|these|slide|slides|page|above|previous|more|elaborate|what about|how about|which one|from it|of it|same)\b",
    re.IGNORECASE,
)

_SLIDE_REF_RE = re.compile(r"\b(?:slide|page)\s+(\d+)\b", re.IGNORECASE)

# Queries that ask for general definitions/explanations — route Tier 2 directly when no strong KB hit
_DEFINITIONAL_RE = re.compile(
    r"^(?:what\s+(?:is|are|if|does|do|was|were|can|could)|"
    r"how\s+(?:does|do|is|are|can|to)|"
    r"(?:tell|explain|define|describe|overview|meaning|difference|compare|vs|versus)\b)",
    re.IGNORECASE,
)

_FINANCE_DOMAIN_RE = re.compile(
    r"\b(?:"
    r"cibil|transunion|crif|experian|equifax|mfi|cmr|cir|bureau|credit\s+score|credit\s+report|"
    r"credit\s+history|creditworthiness|credit\s+limit|credit\s+line|credit\s+utilization|"
    r"credit\s+risk|credit\s+card|thin[\s-]file|ntc|new[\s-]to[\s-]credit|tradeline|trade[\s-]line|"
    r"enquiry|enquiries|inquiry|inquiries|dpd|days\s+past\s+due|npa|non[\s-]performing|"
    r"ltv|loan[\s-]to[\s-]value|foir|dti|emi|loan|loans|lending|lender|lenders|borrower|"
    r"underwriting|default|delinquen\w*|written[\s-]off|write[\s-]off|settlement|restructur\w*|"
    r"provisioning|moratorium|collateral|guarantor|co[\s-]applicant|overdue|repayment|"
    r"interest\s+rate|apr|irr|sanction|disburse\w*|origination|los|lms|stp|"
    r"rbi|reserve\s+bank|sebi|nabard|sidbi|nbfc|nbfcs|bank|banks|banking|msme|msmes|sme|"
    r"shg|jlg|microfinance|commercial\s+loan|retail\s+loan|home\s+loan|personal\s+loan|"
    r"auto\s+loan|working\s+capital|overdraft|cash\s+credit|kcc|mudra|kyc|ckyc|ekyc|"
    r"pan|aadhaar|account\s+aggregator|fintech|basel|ecl|ifrs|"
    r"spark\s+sql|sql|data\s+dictionary|pre[\s-]aggregat\w*|roe|roa|ebitda|dscr|icr|"
    r"debt\s+ratio|current\s+ratio|financial\s+ratio\w*|portfolio|vintage|attrition|roll\s+rate|"
    r"pd|lgd|ead|scorecard|gini|ks\s+statistic|psi|arrear\w*|sma[\s-]?[012]?|par\b|"
    r"recovery|collection\w*|compliance|aml|repo\s+rate|crr|slr|inflation|bond\w*|equity|"
    r"balance\s+sheet|cash\s+flow|liquidity|solvency|capital\s+adequacy|chargeback|fraud|"
    r"finance|financial|mortgage|dispute|sla|scoring|score\s+band"
    r")\b",
    re.IGNORECASE,
)

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "what", "which", "who", "whom",
    "where", "when", "why", "how", "in", "on", "at", "to", "for", "of", "and",
    "or", "with", "by", "from", "about", "me", "my", "our", "we", "you", "your",
    "today", "todays", "show", "tell", "give", "please", "can", "could", "does",
    "do", "did", "be", "been", "being", "as", "into", "this", "that", "these",
    "won", "write", "make", "explain", "define", "meaning", "overview", "difference",
    "between", "compare", "versus", "vs", "if", "all", "some", "share", "list",
}

_VERSION_COMPARE_RE = re.compile(
    r"\b(?:old|older|new|newer|latest|previous|outdated|superseded|version|versions|"
    r"compare|comparison|diff|difference|differences|changes|evolution|history|"
    r"all\s+docs?|all\s+decks?|v[2-9](?:\.\d+)?)\b",
    re.IGNORECASE,
)

# Product-domain regexes (word-boundary safe so acronyms like 'cir' never match unrelated words)
_PRODUCT_DOMAIN_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "MFI": (
        re.compile(r"\bmfi\b", re.I),
        re.compile(r"\bmicrofinance\b", re.I),
        re.compile(r"\bgrameen\b", re.I),
        re.compile(r"\bshg\b", re.I),
        re.compile(r"\bjlg\b", re.I),
        re.compile(r"\bpar\s*(?:30|60|90)\b", re.I),
        re.compile(r"\bfinancial\s+inclusion\b", re.I),
    ),
    "CONSUMER_CIR": (
        re.compile(r"\bconsumer\s+cir\b", re.I),
        re.compile(r"\bcir\b", re.I),
        re.compile(r"\benhanced\s+consumer\b", re.I),
        re.compile(r"\bcibil\s+score\b", re.I),
        re.compile(r"\bcreditvision\b", re.I),
        re.compile(r"\bdispute\s+(?:sop|resolution)\b", re.I),
        re.compile(r"\b(?:peak|weekly)\s+dpd\b", re.I),
        re.compile(r"\b(?:address_line|enquiry_purpose_cd|trended_dpd)\w*\b", re.I),
    ),
    "COMMERCIAL": (
        re.compile(r"\bcv\s*cmr\b", re.I),
        re.compile(r"\bcommercial\s+(?:rank|report|ntc|lending|cir)\b", re.I),
        re.compile(r"\bcmr(?:[-\s]?(?:10|[1-9]))?\b", re.I),
        re.compile(r"\bmsmes?\b", re.I),
    ),
    "ANALYTICS_IDV": (
        re.compile(r"\btruiq\b", re.I),
        re.compile(r"\bidv\b", re.I),
        re.compile(r"\bidentity\s+verification\b", re.I),
        re.compile(r"\bfi\s+waiver\b", re.I),
        re.compile(r"\bfield\s+investigation\b", re.I),
        re.compile(r"\bportfolio\s+review\b", re.I),
    ),
}

# Common non-entity English/business words allowed without extra reality-gate calls
_SAFE_CONTEXT_WORDS = _STOPWORDS | {
    "much", "many", "more", "most", "less", "high", "low", "good", "bad", "best",
    "rate", "rates", "ratio", "ratios", "score", "scores", "limit", "limits",
    "tenure", "cap", "caps", "norms", "guideline", "guidelines", "rule", "rules",
    "policy", "policies", "calculation", "calculate", "calculated", "formula",
    "example", "examples", "impact", "risk", "risks", "asset", "assets",
    "liability", "liabilities", "capital", "margin", "spread", "yield",
    "customer", "customers", "retail", "corporate", "sector", "inclusion",
    "report", "reports", "rank", "ranks", "model", "models", "feature", "features",
    "benefit", "benefits", "purpose", "usage", "eligibility", "criteria",
    "threshold", "thresholds", "band", "bands", "tier", "tiers", "grade", "grades",
    "cycle", "window", "history", "account", "accounts", "card", "cards",
    "check", "checks", "process", "flow", "status", "active", "closed",
    "settled", "overdue", "current", "old", "older", "new", "newer", "latest",
    "recent", "previous", "outdated", "version", "versions", "document",
    "documents", "doc", "docs", "deck", "decks", "spec", "specs", "table",
    "tables", "column", "columns", "schema", "query", "join", "joins",
    "india", "indian", "mean", "means", "work", "works", "used", "using",
    "need", "needed", "minimum", "maximum", "range", "ranges", "types", "type",
    "days", "months", "years", "monthly", "annual", "yearly", "daily",
    "individual", "business", "enterprise", "small", "medium", "micro",
    "group", "groups", "joint", "self", "help", "validation", "dispute",
    "timeline", "sla", "slide", "slides", "page", "pages", "summary",
}

_DOMAIN_VERIFY_CACHE: dict[str, bool] = {}

_LOCAL_QA_CACHE: dict[tuple[str, str, str, tuple[str, ...]], tuple[float, dict[str, Any]]] = {}
_LOCAL_CACHE_TTL_SEC = 600
_LOCAL_CACHE_MAX = 100


def is_groq_configured() -> bool:
    """Return True when a non-placeholder GROQ_API_KEY is available."""
    key = get_secret("GROQ_API_KEY")
    return bool(key) and "YOUR_GROQ_API_KEY" not in key


def is_configured() -> bool:
    """Return True when Groq API is configured."""
    return is_groq_configured()


def get_active_provider(explicit_provider: str | None = None) -> str:
    """Return the active AI provider ('groq')."""
    return "groq"


def _get_groq_client():
    from groq import Groq

    key = get_secret("GROQ_API_KEY")
    if not key or "YOUR_GROQ_API_KEY" in key:
        raise RuntimeError(
            "GROQ_API_KEY missing. Configure it in .streamlit/secrets.toml or Streamlit Cloud Secrets."
        )
    return Groq(api_key=key)


try:
    import streamlit as _st_mod

    @_st_mod.cache_resource(show_spinner=False)
    def _cached_groq_available_models() -> tuple[str, ...]:
        client = _get_groq_client()
        return tuple(sorted(m.id for m in client.models.list().data))

except Exception:
    _cached_groq_available_models = None  # type: ignore[assignment]


def _get_available_groq_models() -> set[str]:
    """Return active Groq model IDs once at startup (cached via @st.cache_resource)."""
    global _AVAILABLE_GROQ_SET
    if _AVAILABLE_GROQ_SET is not None:
        return _AVAILABLE_GROQ_SET
    try:
        if _cached_groq_available_models is not None:
            ids = set(_cached_groq_available_models())
        else:
            client = _get_groq_client()
            ids = {m.id for m in client.models.list().data}
        if ids:
            _AVAILABLE_GROQ_SET = ids
            return ids
    except Exception:
        pass
    return set()


def get_model_chain(tier: str = "fast") -> list[str]:
    """Return ordered fallback chain of active Groq models for the requested tier."""
    if tier in _RESOLVED_GROQ_MODELS and _RESOLVED_GROQ_MODELS[tier]:
        return list(_RESOLVED_GROQ_MODELS[tier])
    candidates = GROQ_PRIMARY_CANDIDATES if tier == "primary" else GROQ_FAST_CANDIDATES
    available = _get_available_groq_models()
    if available:
        active_chain = [c for c in candidates if c in available]
        if active_chain:
            _RESOLVED_GROQ_MODELS[tier] = active_chain
            return list(active_chain)
    return list(candidates)


def get_model_id(tier: str = "fast", provider: str | None = None) -> str:
    """Resolve the best active Groq model ID for the requested tier."""
    chain = get_model_chain(tier)
    return chain[0]


_resolve_model = get_model_id


def _model_extra_kwargs(model_id: str) -> dict[str, Any]:
    """Keep reasoning overhead minimal on gpt-oss models to respect token caps."""
    if "gpt-oss" in model_id.lower():
        return {"reasoning_effort": "low"}
    return {}


def _effective_max_tokens(model_id: str, max_tokens: int) -> int:
    """Give reasoning models headroom so internal thoughts never truncate the answer."""
    low = model_id.lower()
    if "gpt-oss" in low or "qwen3" in low:
        return max(max_tokens, int(round(max_tokens * 1.65)))
    return max_tokens


def _strip_reasoning_tags(text: str) -> str:
    """Strip any <think>...</think> blocks emitted by reasoning models."""
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    return cleaned.strip()


_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?(?:\s*\|\s*:?-{2,}:?)+\s*\|?\s*$")


def _normalize_pipe_row(line: str, is_sep: bool = False) -> str:
    """Format a Markdown table row with canonical leading/trailing pipes and spacing."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells = [c.strip() for c in s.split("|")]
    if is_sep:
        norm_cells = []
        for c in cells:
            left = ":" if c.startswith(":") else ""
            right = ":" if c.endswith(":") else ""
            norm_cells.append(f"{left}---{right}")
        return "| " + " | ".join(norm_cells) + " |"
    return "| " + " | ".join(cells) + " |"


def normalize_markdown(md_text: str) -> str:
    """Normalize LLM Markdown so bold spans, nested lists, and GFM tables render cleanly natively."""
    text = _strip_reasoning_tags((md_text or "").replace("\r\n", "\n"))
    text = re.sub(r"[\u2010\u2011]", "-", text)
    text = re.sub(r"[\u202f\u00a0]", " ", text)
    if not text:
        return ""

    parts = re.split(r"(```[\s\S]*?```)", text)
    out_parts: list[str] = []

    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out_parts.append(part)
            continue

        seg = part
        # Expand inline/leading unicode bullets into valid Markdown lists
        seg = re.sub(r"(?<=[^\n])\s+•\s+", "\n- ", seg)
        seg = re.sub(r"(?m)^([ \t]*)•\s+", lambda m: ("  - " if m.group(1) else "- "), seg)

        # Fix doubled/triple bold markers (e.g. ****How they work:** -> **How they work:**)
        seg = re.sub(r"\*{3,}([^*\n]+?)\*{2,}", r"**\1**", seg)
        seg = re.sub(r"\*{2}([^*\n]+?)\*{3,}", r"**\1**", seg)
        seg = re.sub(r"(?<!\*)\*\*[ \t]+([^\*\n]+?)[ \t]*\*\*(?!\*)", r"**\1**", seg)
        seg = re.sub(r"(?<!\*)\*\*([^\*\n]+?)[ \t]+\*\*(?!\*)", r"**\1**", seg)
        # Prevent closing bold spans from gluing to adjacent words (e.g., **Outdated**and**Superseded**)
        seg = re.sub(r"(\*\*[^*\n]+?\*\*)(?=[A-Za-z])", r"\1 ", seg)
        seg = re.sub(r"([A-Za-z])(\*\*[A-Za-z])", r"\1 \2", seg)
        # Escape literal currency $ before digits so Streamlit KaTeX never swallows text between two $
        seg = re.sub(r"(?<!\\)\$(\d)", r"\\$\1", seg)

        # Un-collapse single-line pipe tables (e.g. "| A | B | | --- | --- | | 1 | 2 |")
        expanded_lines: list[str] = []
        for raw_line in seg.splitlines():
            if "|" in raw_line and re.search(r"\|\s+\|\s*:?-{2,}:?", raw_line):
                split_line = re.sub(r"\|\s+\|", "|\n|", raw_line)
                expanded_lines.extend(split_line.splitlines())
            else:
                expanded_lines.append(raw_line)

        # Ensure clean spacing & blank lines around table blocks and lists
        norm_lines: list[str] = []
        in_table = False
        for i, line in enumerate(expanded_lines):
            stripped = line.strip()
            is_sep = bool(_TABLE_SEP_RE.match(stripped))
            next_is_sep = (
                i + 1 < len(expanded_lines)
                and bool(_TABLE_SEP_RE.match(expanded_lines[i + 1].strip()))
            )
            has_pipe_row = (
                is_sep
                or next_is_sep
                or (stripped.startswith("|") and stripped.count("|") >= 2)
                or (in_table and stripped.count("|") >= 2)
            )
            if has_pipe_row:
                if not in_table and norm_lines and norm_lines[-1].strip() != "":
                    norm_lines.append("")
                in_table = True
                norm_lines.append(_normalize_pipe_row(stripped, is_sep=is_sep))
                continue

            if in_table:
                in_table = False
                if stripped != "":
                    norm_lines.append("")

            norm_lines.append(line)

        seg = "\n".join(norm_lines)
        # Ensure blank line before headings and before a new list (leaving multi-item lists tight)
        seg = re.sub(r"(?m)([^\n])\n(#{1,4}\s+)", r"\1\n\n\2", seg)
        seg = re.sub(
            r"(?m)^(?!\s*(?:[-*+]|\d+\.)\s)([^\n]+)\n([ \t]*(?:[-*+]|\d+\.)\s)",
            r"\1\n\n\2",
            seg,
        )
        seg = re.sub(r"\n{3,}", "\n\n", seg)
        out_parts.append(seg.strip())

    return "\n\n".join(p for p in out_parts if p).strip()


def _invoke_groq(
    *,
    tier: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    json_mode: bool,
) -> tuple[str, int, str]:
    """Invoke Groq with automatic fallback across the active model chain on 400/404/429."""
    client = _get_groq_client()
    chain = get_model_chain(tier)
    last_exc: Exception | None = None

    for model_id in chain:
        extra = _model_extra_kwargs(model_id)
        eff_max = _effective_max_tokens(model_id, max_tokens)
        try:
            if json_mode:
                try:
                    resp = client.chat.completions.create(
                        model=model_id,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=eff_max,
                        response_format={"type": "json_object"},
                        **extra,
                    )
                except Exception:
                    resp = client.chat.completions.create(
                        model=model_id,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=eff_max,
                        **extra,
                    )
            else:
                resp = client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=eff_max,
                    **extra,
                )
            content = _strip_reasoning_tags(resp.choices[0].message.content or "")
            if not content:
                last_exc = RuntimeError(f"Empty response from {model_id}")
                continue
            tokens = int(getattr(getattr(resp, "usage", None), "total_tokens", 0) or 0)
            return content, tokens, model_id
        except Exception as exc:
            last_exc = exc
            continue

    raise RuntimeError(f"All Groq models in '{tier}' chain failed: {last_exc}")


def _call_with_fallback(
    *,
    tier: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    json_mode: bool = False,
    provider: str | None = None,
) -> tuple[str, int, str, str]:
    """Execute completion on Groq."""
    content, tokens, model_id = _invoke_groq(
        tier=tier,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        json_mode=json_mode,
    )
    return content, tokens, model_id, "Groq"


def is_greeting_query(text: str) -> bool:
    """Return True for simple greetings/help prompts that need 0 LLM tokens."""
    return bool(_GREETING_RE.match((text or "").strip()))


def extract_slide_or_page_ref(text: str) -> int | None:
    """Extract an explicit slide/page number if the user asks for one (e.g., 'slide 7')."""
    m = _SLIDE_REF_RE.search(text or "")
    return int(m.group(1)) if m else None


def format_chat_history(
    messages: list[dict[str, Any]],
    max_turns: int = 3,
    max_chars: int = 250,
) -> list[dict[str, str]]:
    """Return rolling window of last max_turns (max 6 messages), trimmed to <= max_chars each."""
    if not messages:
        return []
    window = messages[-(max_turns * 2) :]
    formatted: list[dict[str, str]] = []
    for msg in window:
        sender = msg.get("sender") or msg.get("role") or "user"
        if sender not in ("user", "assistant"):
            sender = "user"
        content = re.sub(r"\s+", " ", (msg.get("content") or "")).strip()[:max_chars]
        if content:
            formatted.append({"sender": sender, "content": content})
    return formatted


_FRESH_QUESTION_RE = re.compile(
    r"^(?:what\s+(?:is|if|are)|who\s+(?:is|was|won)|explain|define|give\s+me|how\s+(?:does|do|to)|tell\s+me\s+about|write\s+a)\b",
    re.IGNORECASE,
)


def needs_query_rewrite(query: str, history: list[dict[str, Any]]) -> bool:
    """Only rewrite when history exists AND the query actually references prior context."""
    if not history:
        return False
    cleaned = (query or "").strip()
    if not cleaned:
        return False
    if _FOLLOWUP_RE.search(cleaned):
        return True
    # Standalone definitional / off-topic questions ("What if MFI", "What is MFI Score?") must not inherit old history
    if _FRESH_QUESTION_RE.match(cleaned):
        return False
    return len(cleaned.split()) <= 4


def _deterministic_followup_stitch(query: str, history: list[dict[str, str]]) -> str:
    """Fallback topic stitcher if fast LLM rewrite fails or returns empty."""
    recent_text = " ".join(m["content"] for m in history[-2:]).lower()
    for meta in _lookup_doc_meta_map().values():
        title = str(meta.get("title") or "").strip()
        if title and title.lower() in recent_text and title.lower() not in query.lower():
            return f"{title} {query}".strip()
    return f"{history[-2]['content'][:60]} {query}".strip() if len(history) >= 2 else query


def rewrite_followup_query(
    query: str,
    history: list[dict[str, Any]],
    provider: str | None = None,
) -> tuple[str, int]:
    """Rewrite a follow-up question into a standalone search query using fast tier."""
    trimmed = format_chat_history(history, max_turns=3, max_chars=250)
    if not needs_query_rewrite(query, trimmed):
        return query.strip(), 0

    history_lines = "\n".join(f"{m['sender'].title()}: {m['content']}" for m in trimmed)
    model_id = get_model_id("fast")
    cap = 120 if "gpt-oss" in model_id.lower() else 45

    try:
        rewritten, tokens_used, _, _ = _call_with_fallback(
            tier="fast",
            messages=[
                {
                    "role": "system",
                    "content": "Rewrite the follow-up into a concise standalone search query (<=12 words). Output ONLY the query.",
                },
                {
                    "role": "user",
                    "content": f"History:\n{history_lines}\nFollow-up: {query}",
                },
            ],
            temperature=0.0,
            max_tokens=cap,
            json_mode=False,
        )
        rewritten = rewritten.strip().strip('"\'')
        if rewritten and len(rewritten) >= 3:
            return rewritten, tokens_used
        return _deterministic_followup_stitch(query, trimmed), tokens_used
    except Exception:
        return _deterministic_followup_stitch(query, trimmed), 0


def detect_query_domains(query: str) -> set[str]:
    """Return the set of CIBIL product domains matched by the query."""
    text = (query or "").strip()
    if not text:
        return set()
    matched = {
        domain
        for domain, patterns in _PRODUCT_DOMAIN_PATTERNS.items()
        if any(p.search(text) for p in patterns)
    }
    # If 'commercial cir' matched both COMMERCIAL and CONSUMER_CIR via '\bcir\b', keep COMMERCIAL
    if "COMMERCIAL" in matched and "CONSUMER_CIR" in matched and re.search(r"\bcommercial\s+cir\b", text, re.I):
        if not re.search(r"\bconsumer\s+cir\b", text, re.I):
            matched.discard("CONSUMER_CIR")
    return matched


def detect_query_domain(query: str) -> str | None:
    """Return the single primary CIBIL product domain for the query, or None if general/multi-domain."""
    matched = detect_query_domains(query)
    return next(iter(matched)) if len(matched) == 1 else None


def is_version_comparison_query(query: str) -> bool:
    """Return True when the user asks to compare, list, or inspect old/new/all document versions."""
    return bool(_VERSION_COMPARE_RE.search(query or ""))


def _doc_declared_domains(ch: dict[str, Any]) -> set[str]:
    """Identify dedicated product domain(s) declared in a chunk's title, product_line, or [Doc:...] header."""
    body = ch.get("content") or ""
    header_line = body.split("\n", 1)[0] if body.startswith("[Doc:") else ""
    meta_text = f"{ch.get('doc_title') or ''} {ch.get('product_line') or ''} {header_line}"
    declared = {
        domain
        for domain, patterns in _PRODUCT_DOMAIN_PATTERNS.items()
        if any(p.search(meta_text) for p in patterns)
    }
    return declared


def _chunk_matches_domain(ch: dict[str, Any], domain: str) -> bool:
    """Return True only when the chunk belongs to `domain`, preventing dedicated cross-product leakage."""
    patterns = _PRODUCT_DOMAIN_PATTERNS.get(domain, ())
    if not patterns:
        return True
    declared = _doc_declared_domains(ch)
    if declared:
        # Dedicated product docs only match their own declared domain(s)
        return domain in declared
    # Multi-product compendiums / enterprise catalogs match only if this specific chunk body covers the domain
    body = ch.get("content") or ""
    body_only = body.split("\n", 1)[1] if body.startswith("[Doc:") and "\n" in body else body
    return any(p.search(body_only) for p in patterns)


def filter_domain_chunks(
    domain_or_domains: str | set[str] | None,
    chunks: list[dict[str, Any]],
    *,
    min_similarity: float = 0.52,
    domain_min_similarity: float = 0.40,
) -> list[dict[str, Any]]:
    """Drop cross-product leakage and apply stricter relevance floors."""
    if not chunks:
        return []

    if isinstance(domain_or_domains, str):
        domains = {domain_or_domains}
    elif isinstance(domain_or_domains, set):
        domains = domain_or_domains
    else:
        domains = set()

    filtered: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, int]] = set()

    for ch in chunks:
        sim = float(ch.get("similarity", 0.0))
        rrf = float(ch.get("rrf_score", 0.0))
        has_fts = rrf > 0.0167
        is_expanded = bool(ch.get("_expanded_doc"))

        if domains:
            if not any(_chunk_matches_domain(ch, d) for d in domains):
                continue
            if not (is_expanded or has_fts or sim >= domain_min_similarity):
                continue
        else:
            if not (is_expanded or has_fts or sim >= min_similarity):
                continue

        dedup_key = (
            str(ch.get("doc_title") or "").strip().lower(),
            str(ch.get("doc_version") or "").strip().lower(),
            int(ch.get("page_or_slide") or 0),
        )
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        filtered.append(ch)

    return filtered


def select_diverse_chunks(
    chunks: list[dict[str, Any]],
    *,
    is_comparison: bool = False,
    max_chunks: int | None = None,
) -> list[dict[str, Any]]:
    """Select balanced chunks across documents (guaranteeing old & new doc representation on comparisons)."""
    if not chunks:
        return []

    cap = max_chunks if max_chunks is not None else (9 if is_comparison else 4)
    status_priority = {"Approved": 0, "Under Review": 1, "Outdated": 2}

    # Deduplicate identical (title, version, page) first
    unique_chunks: list[dict[str, Any]] = []
    seen_pages: set[tuple[str, str, int]] = set()
    for ch in chunks:
        k = (
            str(ch.get("doc_title") or "").strip().lower(),
            str(ch.get("doc_version") or "").strip().lower(),
            int(ch.get("page_or_slide") or 0),
        )
        if k not in seen_pages:
            seen_pages.add(k)
            unique_chunks.append(ch)

    if not is_comparison:
        ranked = sorted(
            unique_chunks,
            key=lambda c: (
                status_priority.get(str(c.get("doc_status", "Approved")), 1),
                -float(c.get("rrf_score", 0.0)),
                -float(c.get("similarity", 0.0)),
            ),
        )
        # Allow at most 2 chunks per document so other relevant docs aren't crowded out
        picked: list[dict[str, Any]] = []
        per_doc: dict[str, int] = {}
        for ch in ranked:
            doc_key = str(ch.get("document_id") or ch.get("doc_title") or "")
            if per_doc.get(doc_key, 0) < 2:
                picked.append(ch)
                per_doc[doc_key] = per_doc.get(doc_key, 0) + 1
                if len(picked) >= cap:
                    break
        return picked

    # Comparison / "old and new docs" mode: pick the single best chunk per distinct document first
    best_per_doc: dict[tuple[str, str], dict[str, Any]] = {}
    leftovers: list[dict[str, Any]] = []
    for ch in unique_chunks:
        doc_key = (
            str(ch.get("doc_title") or "").strip().lower(),
            str(ch.get("doc_version") or "").strip().lower(),
        )
        existing = best_per_doc.get(doc_key)
        score = (
            1 if int(ch.get("page_or_slide") or 0) == 1 else 0,
            float(ch.get("rrf_score", 0.0)),
            float(ch.get("similarity", 0.0)),
        )
        if existing is None:
            best_per_doc[doc_key] = ch
        else:
            ex_score = (
                1 if int(existing.get("page_or_slide") or 0) == 1 else 0,
                float(existing.get("rrf_score", 0.0)),
                float(existing.get("similarity", 0.0)),
            )
            if score > ex_score:
                leftovers.append(existing)
                best_per_doc[doc_key] = ch
            else:
                leftovers.append(ch)

    def _ver_num(v: str) -> float:
        m = re.search(r"(\d+(?:\.\d+)?)", v or "")
        return float(m.group(1)) if m else 0.0

    # Order distinct docs cleanly: dedicated product docs before compendiums, then Approved -> Under Review -> Outdated
    distinct_docs = sorted(
        best_per_doc.values(),
        key=lambda c: (
            0 if _doc_declared_domains(c) else 1,
            status_priority.get(str(c.get("doc_status", "Approved")), 1),
            -_ver_num(str(c.get("doc_version") or "")),
            str(c.get("doc_title") or ""),
        ),
    )
    if len(distinct_docs) >= 2 or len(distinct_docs) >= cap:
        return distinct_docs[:cap]

    # Top up only when a single doc matched so detail slides still appear
    leftovers_sorted = sorted(
        leftovers,
        key=lambda c: (-float(c.get("rrf_score", 0.0)), -float(c.get("similarity", 0.0))),
    )
    return (distinct_docs + leftovers_sorted)[:cap]


def _unrecognized_subject_tokens(query: str) -> list[str]:
    """Return alphabetic tokens (>=3 chars) not recognized as stopwords, safe words, or known finance terms."""
    out: list[str] = []
    for t in re.findall(r"[a-z]+", (query or "").lower()):
        if len(t) < 3 or t in _SAFE_CONTEXT_WORDS:
            continue
        if _FINANCE_DOMAIN_RE.fullmatch(t):
            continue
        out.append(t)
    return out


def _verify_genuine_financial_query(query: str) -> bool:
    """Ask Groq fast tier whether a query with unfamiliar terms is a genuine financial/credit concept."""
    norm = re.sub(r"\s+", " ", (query or "").strip().lower())
    if norm in _DOMAIN_VERIFY_CACHE:
        return _DOMAIN_VERIFY_CACHE[norm]
    if not is_configured():
        return False
    try:
        ans, _, _ = _invoke_groq(
            tier="fast",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a strict financial and credit-bureau gatekeeper for TransUnion CIBIL. "
                        "Reply ONLY VALID or INVALID.\n"
                        "- Reply VALID ONLY if the question is about a real-world banking, finance, RBI, "
                        "credit bureau (CIBIL/Experian/Equifax/CRIF), lending, risk, data/SQL, or enterprise analytics concept.\n"
                        "- Reply INVALID if it asks about a fictional, anime, gaming, pop-culture, nonsensical, "
                        "or made-up/non-existent product or entity (e.g., 'Bankai CIR', 'Naruto score', 'Hogwarts loan'), "
                        "or non-business trivia."
                    ),
                },
                {"role": "user", "content": query[:240]},
            ],
            temperature=0.0,
            max_tokens=64,
            json_mode=False,
        )
        verdict = ans.strip().upper().startswith("VALID")
        _DOMAIN_VERIFY_CACHE[norm] = verdict
        return verdict
    except Exception:
        return False


def _classify_business_domain(query: str) -> bool:
    """Lightweight fallback domain check for queries outside the fast regex."""
    return _verify_genuine_financial_query(query)


def is_financial_domain_query(query: str) -> bool:
    """Return True when a query is a genuine finance/credit/banking/RBI/risk/analytics question."""
    text = (query or "").strip()
    if not text:
        return False
    if _OBVIOUS_TRIVIA_RE.search(text):
        return False
    if _FINANCE_DOMAIN_RE.search(text):
        # If an unfamiliar proper/subject word appears alongside a finance term (e.g., 'Bankai CIR'),
        # verify it is a genuine real-world banking/bureau concept before allowing Tier 2 generation.
        if _unrecognized_subject_tokens(text):
            return _verify_genuine_financial_query(text)
        return True
    return _verify_genuine_financial_query(text)


def filter_relevant_chunks(
    query: str,
    chunks: list[dict[str, Any]],
    min_similarity: float = 0.40,
    semantic_pass_similarity: float = 0.65,
    max_chunks: int | None = None,
) -> list[dict[str, Any]]:
    """Tier 1 Knowledge-Base gate: domain-scoped, anti-hallucination, version-aware chunk filtering."""
    if not chunks:
        return []
    is_cmp = is_version_comparison_query(query)
    cap = max_chunks if max_chunks is not None else (9 if is_cmp else 4)

    domains = detect_query_domains(query)
    scoped_chunks = filter_domain_chunks(
        domains if domains else None,
        chunks,
        min_similarity=0.52 if not domains else min_similarity,
        domain_min_similarity=min_similarity,
    )
    if not scoped_chunks:
        return []

    q_tokens = [
        t for t in re.findall(r"[a-z0-9]+", (query or "").lower())
        if len(t) >= 2 and t not in _STOPWORDS
    ]
    subject_tokens = _unrecognized_subject_tokens(query)
    relevant: list[dict[str, Any]] = []
    for ch in scoped_chunks:
        sim = float(ch.get("similarity", 0.0))
        rrf = float(ch.get("rrf_score", 0.0))
        has_fts = rrf > 0.0167
        is_expanded = bool(ch.get("_expanded_doc"))
        content_lower = (ch.get("content") or "").lower()
        title_lower = (ch.get("doc_title") or "").lower()
        combined_lower = f"{title_lower} {content_lower}"

        # Guard against generic acronym matches when a distinctive unknown subject token is missing
        # (e.g. "what is Bankai CIR" must NOT pull Consumer CIR chunks when "bankai" is absent).
        if subject_tokens and not any(st_tok in combined_lower for st_tok in subject_tokens):
            continue

        if is_expanded:
            relevant.append(ch)
            continue

        if not has_fts and sim < min_similarity:
            continue

        kw_hits = sum(1 for t in q_tokens if t in combined_lower) if q_tokens else 0
        kw_ratio = (kw_hits / len(q_tokens)) if q_tokens else 0.0
        strong_kw = (
            (len(q_tokens) == 1 and kw_hits == 1)
            or (kw_hits >= 2 and kw_ratio >= 0.50)
        )
        if has_fts or strong_kw or sim >= semantic_pass_similarity or (domains and sim >= 0.45):
            relevant.append(ch)

    return select_diverse_chunks(relevant, is_comparison=is_cmp, max_chunks=cap)


def _last_turn_was_financial(history: list[dict[str, Any]] | None) -> bool:
    """Return True when the most recent assistant message in history was Tier 2 General Financial."""
    for m in reversed(history or []):
        if (m.get("sender") or m.get("role")) == "assistant":
            return m.get("confidence") == "General Financial"
    return False


def route_query_tier(
    query: str,
    chunks: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
    raw_query: str | None = None,
) -> tuple[int, list[dict[str, Any]]]:
    """Route a non-restricted query cleanly across Tier 1 (Internal KB), Tier 2 (Financial), or Tier 3 (Off-topic).

    Routing logic:
    - Tier 1 (Internal CIBIL KB): Strong domain-scoped KB chunks exist AND query is specific
      (or asks for old/new doc versions / comparisons).
    - Tier 2 (General Financial Intelligence): Verified real-world financial-domain query with no
      strong KB match, OR a bare definitional question ("what is MFI").
    - Tier 3 (Off-Topic / Unrecognized Refusal): Non-business trivia or fictional/unverified terms.
    """
    effective_q = (raw_query or query or "").strip()
    is_cmp = is_version_comparison_query(effective_q) or is_version_comparison_query(query)
    relevant = filter_relevant_chunks(query, chunks)

    if relevant:
        q_tokens = [
            t for t in re.findall(r"[a-z0-9]+", (query or "").lower())
            if len(t) >= 2 and t not in _STOPWORDS
        ]
        is_definitional = (
            not is_cmp
            and bool(_DEFINITIONAL_RE.match(effective_q))
            and len(q_tokens) <= 3
        )
        top_sim = max(float(c.get("similarity", 0.0)) for c in relevant)

        if not is_definitional or top_sim >= 0.68:
            return 1, relevant

    q_fin = is_financial_domain_query(query) or (raw_query and is_financial_domain_query(raw_query))
    if q_fin:
        return 2, []
    # Keep Tier 2 follow-ups ("How is it calculated?", "Give examples") in Tier 2
    if _last_turn_was_financial(history) and _FOLLOWUP_RE.search(effective_q):
        return 2, []
    return 3, []


def _extract_json(raw_text: str) -> dict[str, Any]:
    """Parse JSON safely from an LLM response, stripping markdown code fences if present."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1)
    return json.loads(cleaned)


def _create_json_completion(
    prompt: str,
    *,
    tier: str = "primary",
    temperature: float = 0.0,
    max_tokens: int = 380,
    provider: str | None = None,
) -> tuple[dict[str, Any], int, str]:
    """Call active provider with structured JSON mode + fallback; return (json, tokens, provider_used)."""
    raw, tokens_used, _, provider_used = _call_with_fallback(
        tier=tier,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=max_tokens,
        json_mode=True,
        provider=provider,
    )
    return _extract_json(raw), tokens_used, provider_used


def _keyword_overlap_ratio(query: str, chunks: list[dict[str, Any]]) -> float:
    tokens = [
        t for t in re.findall(r"[a-z0-9]+", (query or "").lower())
        if len(t) >= 2 and t not in _STOPWORDS
    ]
    if not tokens:
        return 0.0
    combined = " ".join((c.get("content") or "").lower() for c in chunks[:3])
    hits = sum(1 for t in tokens if t in combined)
    return hits / len(tokens)


def _compute_grounding_confidence(
    query: str,
    chunks: list[dict[str, Any]],
    refused: bool,
) -> str:
    """Compute High / Medium / Low Grounding Confidence from similarity & keyword overlap."""
    if refused or not chunks:
        return "Low"
    top_sim = max(float(c.get("similarity", 0.0)) for c in chunks)
    kw_overlap = _keyword_overlap_ratio(query, chunks)
    if top_sim >= 0.65 or (top_sim >= 0.55 and kw_overlap >= 0.40):
        return "High"
    if top_sim >= 0.48 or kw_overlap >= 0.25:
        return "Medium"
    return "Low"


def _order_and_cap_chunks(query: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order and diversify chunks across documents (up to 9 for version comparisons, 4 otherwise)."""
    is_cmp = is_version_comparison_query(query)
    return select_diverse_chunks(chunks, is_comparison=is_cmp, max_chunks=(9 if is_cmp else 4))


def _build_qa_messages(
    query: str,
    ordered_chunks: list[dict[str, Any]],
    user_role: str,
    chat_history: list[dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Build executive Claude-style Q&A messages grounded strictly in retrieved sources."""
    is_cmp = is_version_comparison_query(query)
    cap = 9 if is_cmp else 4
    snippet_limit = 900 if is_cmp else 1200
    capped_chunks = ordered_chunks[:cap]
    context_blocks = []
    for idx, ch in enumerate(capped_chunks, start=1):
        snippet = (ch.get("content") or "")[:snippet_limit]
        context_blocks.append(
            f"[{idx}] {ch.get('doc_title')} ({ch.get('doc_version')}, {ch.get('doc_status')}, "
            f"Ref {ch.get('page_or_slide')}, Owner {ch.get('owner_name')})\n{snippet}"
        )

    src_range = f"[1]-[{len(capped_chunks)}]" if capped_chunks else "[1]"
    cmp_guidance = (
        "- When comparing or listing old vs. new docs, organize clearly by **Current Approved** vs. "
        "**Under Review** vs. **Outdated / Superseded** documents, cite EVERY relevant old and new "
        "document provided in Sources with its `[n]` marker, and include a compact comparison Markdown table.\n"
        "- If the user asks for old/older versions of a product and only current version(s) exist in Sources, "
        "state clearly that no older versions exist in the Knowledge Base.\n"
        if is_cmp
        else "- Use a compact Markdown table when comparing 2+ tiers, ranks, or versions.\n"
    )

    system_prompt = (
        f"You are Synapse AI for TransUnion CIBIL ({user_role}). "
        f"Write in crisp, executive Claude style using ONLY facts from Sources {src_range}.\n"
        "Formatting & grounding rules:\n"
        "- Start directly with a clear 1-2 sentence executive answer (no filler like 'Based on the provided context').\n"
        "- Follow with structured Markdown bullets (`- **Bold lead-in:** concise explanation`), one bullet per line, with proper spacing.\n"
        f"{cmp_guidance}"
        "- Cite with plain ASCII brackets `[1]`, `[2]`, ... immediately after facts (NEVER use `【1†...】`). Cite ONLY facts present in Sources; never add outside knowledge or fabricate versions.\n"
        f'- Flag `Outdated` and `Under Review` sources explicitly. If Sources do not support the question, reply exactly: "{REFUSAL_MESSAGE}"'
    )
    history_block = ""
    if chat_history:
        history_block = (
            "Recent Chat:\n"
            + "\n".join(f"{m['sender'].title()}: {m['content']}" for m in chat_history)
            + "\n\n"
        )
    user_prompt = f"{history_block}Q: {query}\n\nSources:\n" + "\n---\n".join(context_blocks)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    return capped_chunks, messages


def _lookup_doc_meta_map() -> dict[str, dict[str, Any]]:
    """Best-effort cached lookup of {document_id: doc_row} for storage_path/file_ext enrichment."""
    try:
        from services.supabase_client import fetch_documents, is_configured

        if not is_configured():
            return {}
        return {str(d["id"]): d for d in fetch_documents() if d.get("id")}
    except Exception:
        return {}


def enrich_citations_with_doc_meta(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure each citation dict includes storage_path & file_ext for View Doc and Role-Safe download."""
    if not citations:
        return []
    need_lookup = any(
        c.get("document_id") and (not c.get("storage_path") or not c.get("file_ext"))
        for c in citations
    )
    doc_map = _lookup_doc_meta_map() if need_lookup else {}
    enriched: list[dict[str, Any]] = []
    for c in citations:
        row = dict(c)
        meta = doc_map.get(str(row.get("document_id") or ""), {})
        if meta:
            row.setdefault("storage_path", meta.get("storage_path"))
            if not row.get("storage_path"):
                row["storage_path"] = meta.get("storage_path")
            if not row.get("file_ext"):
                row["file_ext"] = meta.get("file_ext")
            if not row.get("doc_title"):
                row["doc_title"] = meta.get("title")
            if not row.get("doc_version"):
                row["doc_version"] = meta.get("version")
            if not row.get("owner_name"):
                row["owner_name"] = meta.get("owner_name")
            if not row.get("doc_status"):
                row["doc_status"] = meta.get("status")
        enriched.append(row)
    return enriched


def finalize_qa_answer(
    query: str,
    raw_answer: str,
    capped_chunks: list[dict[str, Any]],
    *,
    latency_ms: int = 0,
    tokens_used: int = 0,
    cached: bool = False,
    model_id: str = "",
    provider_used: str = "Groq",
) -> dict[str, Any]:
    """Normalize citations/markdown and filter citations to ONLY actually cited sources."""
    answer = normalize_markdown(raw_answer) or REFUSAL_MESSAGE
    answer = re.sub(r"\[Source\s+(\d+)\]", r"[\1]", answer)
    answer = re.sub(r"【(?:Source\s*)?(\d+)(?:†[^】]*)?】", r"[\1]", answer)
    # Expand comma-separated brackets like "[1, 2, 3]" into "[1][2][3]" so every cited doc maps cleanly
    answer = re.sub(
        r"\[(\d+(?:\s*,\s*\d+)+)\]",
        lambda m: "".join(f"[{n.strip()}]" for n in m.group(1).split(",")),
        answer,
    )

    refused = "no approved document in your access scope answers this question" in answer.lower()
    confidence = _compute_grounding_confidence(query, capped_chunks, refused)
    top_sim = max((float(c.get("similarity", 0.0)) for c in capped_chunks), default=0.0)

    if refused:
        citations: list[dict[str, Any]] = []
    else:
        seen_indices: list[int] = []
        for m in re.finditer(r"\[(\d+)\]", answer):
            n = int(m.group(1))
            if 1 <= n <= len(capped_chunks) and n not in seen_indices:
                seen_indices.append(n)

        if seen_indices:
            remap = {old_idx: new_idx for new_idx, old_idx in enumerate(seen_indices, start=1)}
            answer = re.sub(
                r"\[(\d+)\]",
                lambda m: f"[{remap[int(m.group(1))]}]" if int(m.group(1)) in remap else m.group(0),
                answer,
            )
            selected = [(remap[old_idx], capped_chunks[old_idx - 1]) for old_idx in seen_indices]
        else:
            selected = []

        raw_citations = [
            {
                "source_num": src_num,
                "document_id": ch.get("document_id"),
                "storage_path": ch.get("storage_path"),
                "file_ext": ch.get("file_ext"),
                "doc_title": ch.get("doc_title"),
                "doc_version": ch.get("doc_version"),
                "doc_status": ch.get("doc_status"),
                "owner_name": ch.get("owner_name"),
                "page_or_slide": ch.get("page_or_slide"),
                "section_tag": ch.get("section_tag"),
                "similarity": round(float(ch.get("similarity", 0.0)), 3),
                "rrf_score": round(float(ch.get("rrf_score", 0.0)), 5),
                "content": ch.get("content"),
            }
            for src_num, ch in selected
        ]
        citations = enrich_citations_with_doc_meta(raw_citations)

    return {
        "answer": answer,
        "citations": citations,
        "confidence": confidence,
        "refused": refused,
        "top_similarity": round(top_sim, 3),
        "latency_ms": latency_ms,
        "tokens_used": tokens_used,
        "cached": cached,
        "model": model_id,
        "provider_used": provider_used,
    }


def _stream_groq(
    messages: list[dict[str, str]],
    meta_out: dict[str, Any],
    *,
    tier: str = "fast",
    temperature: float = 0.05,
    max_tokens: int = 300,
) -> Iterator[str]:
    """Stream tokens from Groq with automatic model-chain fallback if the stream errors or returns empty."""
    client = _get_groq_client()
    chain = get_model_chain(tier)
    last_exc: Exception | None = None

    for model_id in chain:
        extra = _model_extra_kwargs(model_id)
        eff_max = _effective_max_tokens(model_id, max_tokens)
        meta_out["model"] = model_id
        emitted_any = False
        in_think = False
        try:
            try:
                stream = client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=eff_max,
                    stream=True,
                    stream_options={"include_usage": True},
                    **extra,
                )
            except Exception:
                stream = client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=eff_max,
                    stream=True,
                    **extra,
                )
            for event in stream:
                usage = getattr(event, "usage", None)
                if usage and getattr(usage, "total_tokens", None):
                    meta_out["tokens_used"] = int(usage.total_tokens)
                choices = getattr(event, "choices", None) or []
                if choices:
                    delta = getattr(choices[0], "delta", None)
                    text = getattr(delta, "content", None) if delta else None
                    if text:
                        # Filter <think>...</think> if emitted by reasoning models
                        if "<think>" in text:
                            in_think = True
                        if in_think:
                            if "</think>" in text:
                                in_think = False
                                text = text.split("</think>", 1)[1]
                            else:
                                continue
                        if text:
                            emitted_any = True
                            yield text
            if emitted_any:
                return
            last_exc = RuntimeError(f"Stream from {model_id} produced no content")
        except Exception as exc:
            if emitted_any:
                raise
            last_exc = exc
            continue

    raise RuntimeError(f"All Groq models in '{tier}' stream chain failed: {last_exc}")


def _build_financial_messages(
    query: str,
    user_role: str,
    chat_history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Build Tier 2 General Financial / Credit Bureau / RBI Intelligence prompt with strict anti-hallucination."""
    system_prompt = (
        f"You are Synapse AI, a senior credit-bureau and banking intelligence advisor for TransUnion CIBIL ({user_role}). "
        "The user asked a general financial, credit bureau, banking, RBI, risk, or analytics question not covered by an internal document.\n"
        "CRITICAL ANTI-HALLUCINATION RULE:\n"
        "- NEVER invent, guess, or fabricate definitions, score ranges, or platforms for unknown, fictional, "
        "or unverified brand/product names (for example 'Bankai CIR' or made-up acronyms). If you are not 100% certain "
        "a product or term exists in real-world banking/RBI/credit bureaus, reply ONLY with:\n"
        f'  "{UNRECOGNIZED_TERM_MESSAGE}"\n\n'
        "When the term IS a genuine financial/credit-bureau concept, respond with executive Claude-style clarity:\n"
        "1. Start immediately with a crisp 1-2 sentence plain-English definition (no robotic filler).\n"
        "2. Follow with 3-4 clean Markdown bullet points (`- **Bold lead-in:** explanation`, one bullet per line) "
        "covering how it works, typical score/metric ranges or thresholds, and why lenders/analysts care.\n"
        "3. Include a compact Markdown comparison table if the user compares two concepts.\n"
        "4. End with one short italic line noting to verify against internal TransUnion CIBIL product specs before sharing externally.\n"
        "NEVER fabricate internal [1] or [2] document citations."
    )
    history_block = ""
    if chat_history:
        history_block = (
            "Recent Chat:\n"
            + "\n".join(f"{m['sender'].title()}: {m['content']}" for m in chat_history)
            + "\n\n"
        )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"{history_block}Q: {query}"},
    ]


def stream_financial_answer(
    query: str,
    history: list[dict[str, Any]] | None = None,
    user_role: str = "Product",
    meta_out: dict[str, Any] | None = None,
    use_cache: bool = True,
) -> Iterator[str]:
    """Stream Tier 2 general financial intelligence answer from primary Groq model."""
    t0 = time.perf_counter()
    meta = meta_out if meta_out is not None else {}
    trimmed_history = format_chat_history(history or [], max_turns=3, max_chars=250)
    history_sig = "|".join(f"{m['sender']}:{m['content'][:60]}" for m in trimmed_history)
    norm_q = re.sub(r"\s+", " ", (query or "").strip().lower())
    cache_key = (norm_q, user_role, "groq_fin", (history_sig,))

    meta["ordered_chunks"] = []

    if use_cache:
        now = time.time()
        entry = _LOCAL_QA_CACHE.get(cache_key)
        if entry and (now - entry[0]) < _LOCAL_CACHE_TTL_SEC:
            cached_res = dict(entry[1])
            meta.update(
                {
                    "tokens_used": 0,
                    "cached": True,
                    "model": cached_res.get("model", ""),
                    "provider_used": cached_res.get("provider_used", "Groq"),
                    "latency_ms": 1,
                    "cached_result": cached_res,
                }
            )
            words = (cached_res.get("answer") or "").split(" ")
            for i in range(0, len(words), 4):
                piece = " ".join(words[i : i + 4])
                if i + 4 < len(words):
                    piece += " "
                yield piece
            return

    messages = _build_financial_messages(query, user_role, chat_history=trimmed_history)
    collected: list[str] = []
    meta["provider_used"] = "Groq"
    meta["cached"] = False

    for tok in _stream_groq(messages, meta, tier="primary", temperature=0.2, max_tokens=700):
        collected.append(tok)
        yield tok

    latency_ms = int((time.perf_counter() - t0) * 1000)
    answer = normalize_markdown("".join(collected))
    if not answer:
        raise RuntimeError("Groq streaming completed with an empty financial answer.")
    if not meta.get("tokens_used"):
        prompt_chars = sum(len(m["content"]) for m in messages)
        meta["tokens_used"] = max(1, (prompt_chars + len(answer)) // 4)
    meta["latency_ms"] = latency_ms

    finalized = {
        "answer": answer,
        "citations": [],
        "confidence": "General Financial",
        "refused": False,
        "tier": 2,
        "top_similarity": 0.0,
        "latency_ms": latency_ms,
        "tokens_used": int(meta["tokens_used"]),
        "cached": False,
        "model": str(meta.get("model", "")),
        "provider_used": "Groq",
    }
    meta["finalized_result"] = finalized

    if use_cache:
        if len(_LOCAL_QA_CACHE) >= _LOCAL_CACHE_MAX:
            oldest_key = min(_LOCAL_QA_CACHE, key=lambda k: _LOCAL_QA_CACHE[k][0])
            _LOCAL_QA_CACHE.pop(oldest_key, None)
        _LOCAL_QA_CACHE[cache_key] = (time.time(), dict(finalized))


def answer_general_financial(
    query: str,
    user_role: str = "Product",
    chat_history: list[dict[str, Any]] | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Synchronously generate a Tier 2 general financial / credit-bureau answer."""
    t0 = time.perf_counter()
    trimmed_history = format_chat_history(chat_history or [], max_turns=3, max_chars=250)
    history_sig = "|".join(f"{m['sender']}:{m['content'][:60]}" for m in trimmed_history)
    norm_q = re.sub(r"\s+", " ", (query or "").strip().lower())
    cache_key = (norm_q, user_role, "groq_fin", (history_sig,))

    if use_cache:
        now = time.time()
        entry = _LOCAL_QA_CACHE.get(cache_key)
        if entry and (now - entry[0]) < _LOCAL_CACHE_TTL_SEC:
            cached_res = dict(entry[1])
            cached_res["cached"] = True
            cached_res["tokens_used"] = 0
            cached_res["latency_ms"] = 1
            return cached_res

    messages = _build_financial_messages(query, user_role, chat_history=trimmed_history)
    answer, tokens_used, model_id, provider_used = _call_with_fallback(
        tier="primary",
        messages=messages,
        temperature=0.2,
        max_tokens=700,
        json_mode=False,
    )
    latency_ms = int((time.perf_counter() - t0) * 1000)
    result = {
        "answer": normalize_markdown(answer),
        "citations": [],
        "confidence": "General Financial",
        "refused": False,
        "tier": 2,
        "top_similarity": 0.0,
        "latency_ms": latency_ms,
        "tokens_used": tokens_used,
        "cached": False,
        "model": model_id,
        "provider_used": provider_used,
    }
    if use_cache:
        if len(_LOCAL_QA_CACHE) >= _LOCAL_CACHE_MAX:
            oldest_key = min(_LOCAL_QA_CACHE, key=lambda k: _LOCAL_QA_CACHE[k][0])
            _LOCAL_QA_CACHE.pop(oldest_key, None)
        _LOCAL_QA_CACHE[cache_key] = (time.time(), dict(result))
    return result


def stream_answer(
    query: str,
    chunks: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
    provider: str | None = None,
    user_role: str = "Product",
    meta_out: dict[str, Any] | None = None,
    use_cache: bool = True,
) -> Iterator[str]:
    """Stream grounded Q&A tokens in real time from Groq."""
    t0 = time.perf_counter()
    meta = meta_out if meta_out is not None else {}

    if not chunks:
        meta.update(
            {
                "ordered_chunks": [],
                "tokens_used": 0,
                "cached": False,
                "model": get_model_id("primary"),
                "provider_used": "Groq",
                "latency_ms": 0,
            }
        )
        yield REFUSAL_MESSAGE
        return

    ordered_chunks = _order_and_cap_chunks(query, chunks)
    trimmed_history = format_chat_history(history or [], max_turns=3, max_chars=250)
    history_sig = "|".join(f"{m['sender']}:{m['content'][:60]}" for m in trimmed_history)
    norm_q = re.sub(r"\s+", " ", (query or "").strip().lower())
    chunk_ids = tuple(str(c.get("chunk_id") or c.get("id") or i) for i, c in enumerate(ordered_chunks))
    cache_key = (norm_q, user_role, "groq_p1", chunk_ids + (history_sig,))

    meta["ordered_chunks"] = ordered_chunks

    if use_cache:
        now = time.time()
        entry = _LOCAL_QA_CACHE.get(cache_key)
        if entry and (now - entry[0]) < _LOCAL_CACHE_TTL_SEC:
            cached_res = dict(entry[1])
            meta.update(
                {
                    "tokens_used": 0,
                    "cached": True,
                    "model": cached_res.get("model", ""),
                    "provider_used": cached_res.get("provider_used", "Groq"),
                    "latency_ms": 1,
                    "cached_result": cached_res,
                }
            )
            # Emit smoothly in small word bursts for visual consistency
            words = (cached_res.get("answer") or "").split(" ")
            for i in range(0, len(words), 4):
                piece = " ".join(words[i : i + 4])
                if i + 4 < len(words):
                    piece += " "
                yield piece
            return

    capped_chunks, messages = _build_qa_messages(
        query, ordered_chunks, user_role, chat_history=trimmed_history
    )
    meta["ordered_chunks"] = capped_chunks

    collected: list[str] = []
    meta["provider_used"] = "Groq"
    meta["cached"] = False
    out_cap = 900 if is_version_comparison_query(query) else 650

    for tok in _stream_groq(messages, meta, tier="primary", temperature=0.1, max_tokens=out_cap):
        collected.append(tok)
        yield tok

    latency_ms = int((time.perf_counter() - t0) * 1000)
    full_raw = "".join(collected)
    if not meta.get("tokens_used"):
        prompt_chars = sum(len(m["content"]) for m in messages)
        meta["tokens_used"] = max(1, (prompt_chars + len(full_raw)) // 4)
    meta["latency_ms"] = latency_ms

    finalized = finalize_qa_answer(
        query,
        full_raw,
        capped_chunks,
        latency_ms=latency_ms,
        tokens_used=int(meta["tokens_used"]),
        cached=False,
        model_id=str(meta.get("model", "")),
        provider_used=str(meta["provider_used"]),
    )
    meta["finalized_result"] = finalized

    if use_cache:
        if len(_LOCAL_QA_CACHE) >= _LOCAL_CACHE_MAX:
            oldest_key = min(_LOCAL_QA_CACHE, key=lambda k: _LOCAL_QA_CACHE[k][0])
            _LOCAL_QA_CACHE.pop(oldest_key, None)
        _LOCAL_QA_CACHE[cache_key] = (time.time(), dict(finalized))


def _execute_qa_completion(
    query: str,
    ordered_chunks: list[dict[str, Any]],
    user_role: str,
    chat_history: list[dict[str, str]] | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    """Run executive Q&A completion on the primary Groq model with automatic fallback."""
    t0 = time.perf_counter()
    capped_chunks, messages = _build_qa_messages(
        query, ordered_chunks, user_role, chat_history=chat_history
    )
    out_cap = 900 if is_version_comparison_query(query) else 650

    answer, tokens_used, model_id, provider_used = _call_with_fallback(
        tier="primary",
        messages=messages,
        temperature=0.1,
        max_tokens=out_cap,
        json_mode=False,
        provider=provider,
    )
    latency_ms = int((time.perf_counter() - t0) * 1000)
    return finalize_qa_answer(
        query,
        answer,
        capped_chunks,
        latency_ms=latency_ms,
        tokens_used=tokens_used,
        cached=False,
        model_id=model_id,
        provider_used=provider_used,
    )


try:
    import streamlit as st

    @st.cache_data(ttl=600, max_entries=100, show_spinner=False)
    def _cached_qa_st(
        normalized_query: str,
        active_role: str,
        active_provider: str,
        chunk_ids: tuple[str, ...],
        history_sig: str,
        chunks_json: str,
        history_json: str,
    ) -> dict[str, Any]:
        chunks = json.loads(chunks_json)
        hist = json.loads(history_json)
        return _execute_qa_completion(
            normalized_query,
            chunks,
            active_role,
            chat_history=hist,
            provider=active_provider,
        )

except Exception:
    _cached_qa_st = None  # type: ignore[assignment]


def clear_qa_cache() -> None:
    """Clear both Streamlit and local fallback Q&A caches."""
    _LOCAL_QA_CACHE.clear()
    if _cached_qa_st is not None:
        try:
            _cached_qa_st.clear()
        except Exception:
            pass


def answer_with_citations(
    query: str,
    chunks: list[dict[str, Any]],
    user_role: str,
    chat_history: list[dict[str, Any]] | None = None,
    use_cache: bool = True,
    provider: str | None = None,
) -> dict[str, Any]:
    """Generate a concise, grounded, cited answer using Groq with local caching."""
    if not chunks:
        return {
            "answer": REFUSAL_MESSAGE,
            "citations": [],
            "confidence": "Low",
            "refused": True,
            "top_similarity": 0.0,
            "latency_ms": 0,
            "tokens_used": 0,
            "cached": False,
            "model": get_model_id("primary"),
            "provider_used": "Groq",
        }

    ordered_chunks = _order_and_cap_chunks(query, chunks)

    trimmed_history = format_chat_history(chat_history or [], max_turns=3, max_chars=250)
    history_sig = "|".join(f"{m['sender']}:{m['content'][:60]}" for m in trimmed_history)
    norm_q = re.sub(r"\s+", " ", (query or "").strip().lower())
    chunk_ids = tuple(str(c.get("chunk_id") or c.get("id") or i) for i, c in enumerate(ordered_chunks))
    cache_key = (norm_q, user_role, "groq_p1", chunk_ids + (history_sig,))

    if use_cache:
        now = time.time()
        entry = _LOCAL_QA_CACHE.get(cache_key)
        if entry and (now - entry[0]) < _LOCAL_CACHE_TTL_SEC:
            cached_res = dict(entry[1])
            cached_res["cached"] = True
            cached_res["tokens_used"] = 0
            cached_res["latency_ms"] = 1
            return cached_res

    result = _execute_qa_completion(
        query,
        ordered_chunks,
        user_role,
        chat_history=trimmed_history,
        provider="groq",
    )

    if use_cache:
        if len(_LOCAL_QA_CACHE) >= _LOCAL_CACHE_MAX:
            oldest_key = min(_LOCAL_QA_CACHE, key=lambda k: _LOCAL_QA_CACHE[k][0])
            _LOCAL_QA_CACHE.pop(oldest_key, None)
        _LOCAL_QA_CACHE[cache_key] = (time.time(), dict(result))

    return result


def detect_conflicts(
    new_doc_title: str,
    new_text: str,
    existing_doc_title: str,
    existing_text: str,
    affected_team: str,
    provider: str | None = None,
) -> dict[str, Any] | None:
    """Compare an updated spec against a linked document using primary reasoning tier."""
    prompt = (
        "Compare UPDATED SPEC vs EXISTING DOC for TransUnion CIBIL. "
        "Flag ONLY real rule clashes, deprecated codes/SLAs, or outdated deck claims. "
        'Return JSON: {"has_conflict":bool,"severity":"Rule Clash"|"Review Needed"|"Outdated Slide",'
        '"old_excerpt":"<=180 chars","new_excerpt":"<=180 chars",'
        '"why_it_clashes":"1 short sentence","recommended_action":"1 short action"}.\n\n'
        f"Team: {affected_team}\n"
        f"UPDATED ({new_doc_title}):\n{new_text[:1100]}\n\n"
        f"EXISTING ({existing_doc_title}):\n{existing_text[:1100]}"
    )

    try:
        parsed, tokens_used, provider_used = _create_json_completion(
            prompt, tier="primary", temperature=0.0, max_tokens=320, provider=provider
        )
    except Exception:
        return None

    if not parsed.get("has_conflict"):
        return None

    severity = parsed.get("severity", "Review Needed")
    if severity not in ("Rule Clash", "Review Needed", "Outdated Slide"):
        severity = "Review Needed"

    why = str(parsed.get("why_it_clashes", "")).strip()
    action = str(parsed.get("recommended_action", "")).strip()
    summary = f"{why} Recommended action: {action}".strip() if action else why

    return {
        "severity": severity,
        "old_excerpt": str(parsed.get("old_excerpt", ""))[:260],
        "new_excerpt": str(parsed.get("new_excerpt", ""))[:260],
        "why_it_clashes": why[:300],
        "recommended_action": action[:220],
        "ai_summary": summary[:450],
        "tokens_used": tokens_used,
        "provider_used": provider_used,
    }


def generate_safe_sql(
    question: str,
    metadata_json: dict[str, Any],
    business_rules: list[str],
    validation_feedback: list[str] | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    """Generate Safe SQL grounded strictly in Data Dictionary using primary reasoning tier."""
    feedback_block = ""
    if validation_feedback:
        feedback_block = "\nFIX ERRORS:\n" + "\n".join(f"- {err}" for err in validation_feedback)

    rules_text = "\n".join(f"- {r[:300]}" for r in business_rules[:3])
    prompt = (
        "SchemaLens for CIBIL (zero live DB/PII). Write Spark SQL using ONLY metadata tables/columns. "
        "Pre-aggregate 1:N/N:M child tables in a CTE (WITH ... GROUP BY ...) before joining parent tables. "
        'Return JSON: {"sql":"...","explanation":"<=2 sentences","join_warnings_addressed":["..."],"matches_bloomfire_rules":true}.\n\n'
        f"Metadata:\n{json.dumps(metadata_json, separators=(',', ':'))[:3200]}\n"
        f"Rules:\n{rules_text}"
        f"{feedback_block}\n"
        f"Question: {question}"
    )

    parsed, tokens_used, provider_used = _create_json_completion(
        prompt, tier="primary", temperature=0.0, max_tokens=380, provider=provider
    )
    return {
        "sql": str(parsed.get("sql", "")).strip(),
        "explanation": str(parsed.get("explanation", "")).strip(),
        "join_warnings_addressed": list(parsed.get("join_warnings_addressed", [])),
        "matches_bloomfire_rules": bool(parsed.get("matches_bloomfire_rules", True)),
        "tokens_used": tokens_used,
        "provider_used": provider_used,
    }


def audit_legacy_sql(
    sql_text: str,
    metadata_json: dict[str, Any],
    business_rules: list[str],
    provider: str | None = None,
) -> dict[str, Any]:
    """Audit a legacy SQL script using the fast tier with compact prompt & token cap."""
    rules_text = "\n".join(f"- {r[:300]}" for r in business_rules[:3])
    prompt = (
        "Audit LEGACY SQL against Data Dictionary & CIBIL rules (unknown/deprecated cols, un-aggregated 1:N joins, PII, rule clashes). "
        'Return JSON: {"status":"PASS"|"WARNINGS"|"FAILED","summary":"1 sentence",'
        '"unknown_or_deprecated":["..."],"join_risks":["..."],"rule_violations":["..."],"recommended_sql":"..."}.\n\n'
        f"Metadata:\n{json.dumps(metadata_json, separators=(',', ':'))[:2800]}\n"
        f"Rules:\n{rules_text}\n"
        f"SQL:\n{sql_text[:1500]}"
    )

    parsed, tokens_used, provider_used = _create_json_completion(
        prompt, tier="fast", temperature=0.0, max_tokens=500, provider=provider
    )
    return {
        "status": str(parsed.get("status", "WARNINGS")),
        "summary": str(parsed.get("summary", "")),
        "unknown_or_deprecated": list(parsed.get("unknown_or_deprecated", [])),
        "join_risks": list(parsed.get("join_risks", [])),
        "rule_violations": list(parsed.get("rule_violations", [])),
        "recommended_sql": str(parsed.get("recommended_sql", "")).strip(),
        "tokens_used": tokens_used,
        "provider_used": provider_used,
    }
