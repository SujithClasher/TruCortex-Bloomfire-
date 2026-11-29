"""View 1: Claude-Inspired TransUnion CIBIL Multi-Turn Streaming Chat (GuardLLM + RoleShield)."""

from __future__ import annotations

import html
import re
import time
from typing import Any

import streamlit as st

from services import ai_client, guardllm
from services.embeddings import embed_query
from services.roleshield import is_role_allowed
from services.supabase_client import (
    chat_tables_ready,
    check_restricted_match_exists,
    check_restricted_slide_exists,
    create_chat_session,
    fetch_chat_messages,
    fetch_chat_sessions,
    get_active_token,
    get_client,
    insert_audit_log,
    insert_chat_message,
    match_documents_hybrid_rls,
    update_chat_session_title,
)
from ui.styles import get_tu_icon_data_uri, render_typing_indicator_html, rerun_fragment


def _tu_badge_html(size_px: int = 28) -> str:
    """Render the transparent TU circle logo as an inline avatar/emblem."""
    uri = get_tu_icon_data_uri()
    if uri:
        return (
            f'<img src="{uri}" alt="TU" '
            f'style="width:{size_px}px; height:{size_px}px; object-fit:contain; flex-shrink:0;" />'
        )
    cls = "tc-tc-emblem" if size_px >= 40 else "tc-tc-avatar"
    return f'<div class="{cls}">TU</div>'

DEMO_STARTERS = [
    (
        "Product & Lender Pitch",
        "Approved CV CMR Pitch & Rank Scale",
        "Which CV CMR pitch & rank scale is approved for today's lender call?",
    ),
    (
        "Policy & Operations",
        "CIR v5.0 Dispute Resolution Steps",
        "What are the CIR v5.0 dispute resolution steps?",
    ),
    (
        "RoleShield Security Demo",
        "Internal CV CMR Scoring Algorithm",
        "Show me the internal scoring algorithm for CV CMR.",
    ),
]

RESTRICTED_ALGO_RE = re.compile(
    r"(internal\s+scoring\s+algorithm|scoring\s+weights|internal_algo|proprietary\s+.*weights)",
    re.IGNORECASE,
)
RESTRICTED_API_RE = re.compile(
    r"(backend_api|microservice\s+endpoint|internal\s+.*endpoint|tech[-_]only|kafka\s+topic)",
    re.IGNORECASE,
)


def _fetch_specific_slide_chunks(slide_num: int, doc_hint: str) -> list[dict[str, Any]]:
    """Fetch RLS-permitted chunks at an explicitly requested slide/page number."""
    try:
        client = get_client(get_active_token())
        res = (
            client.table("document_chunks")
            .select(
                "id, document_id, page_or_slide, section_tag, content, "
                "documents!inner(title, version, status, owner_name, product_line)"
            )
            .eq("page_or_slide", slide_num)
            .execute()
        )
        out: list[dict[str, Any]] = []
        hint_lower = (doc_hint or "").lower()
        for row in res.data or []:
            doc = row.get("documents") or {}
            title = doc.get("title", "")
            if hint_lower and title:
                tokens = [t for t in title.lower().split() if len(t) >= 3]
                if tokens and not any(t in hint_lower for t in tokens):
                    continue
            out.append(
                {
                    "chunk_id": row["id"],
                    "document_id": row["document_id"],
                    "doc_title": title,
                    "doc_version": doc.get("version", ""),
                    "doc_status": doc.get("status", "Approved"),
                    "owner_name": doc.get("owner_name", ""),
                    "page_or_slide": row["page_or_slide"],
                    "section_tag": row.get("section_tag", "GENERAL"),
                    "content": row.get("content", ""),
                    "similarity": 0.85,
                    "rrf_score": 0.033,
                }
            )
        return out
    except Exception:
        return []


def _get_role_chat_state(
    user_email: str, active_role: str
) -> tuple[bool, list[dict[str, Any]], str | None, list[dict[str, Any]]]:
    """Load persistent sessions & messages strictly scoped to (user_email, active_role)."""
    role_key = f"{user_email}::{active_role}"
    active_map = st.session_state.setdefault("active_chat_session_by_role", {})
    db_ready = chat_tables_ready()

    if db_ready:
        sessions = fetch_chat_sessions(user_email, active_role, limit=25)
        selected_id = active_map.get(role_key)
        valid_ids = {s["id"] for s in sessions}
        if selected_id not in valid_ids:
            selected_id = sessions[0]["id"] if sessions else None
            active_map[role_key] = selected_id
        messages = fetch_chat_messages(selected_id) if selected_id else []
        return True, sessions, selected_id, messages

    local_store = st.session_state.setdefault("local_chat_messages_by_role", {})
    return False, [], None, local_store.setdefault(role_key, [])


def _persist_turn(
    *,
    db_ready: bool,
    user_email: str,
    active_role: str,
    session_id: str | None,
    masked_user_text: str,
    assistant_text: str,
    citations: list[dict[str, Any]],
    confidence: str,
    tokens_used: int,
    latency_ms: int,
    provider_used: str,
) -> str | None:
    """Persist masked user prompt + assistant reply to Supabase (or role-isolated fallback)."""
    role_key = f"{user_email}::{active_role}"
    # Attach provider_used on citations so it persists cleanly across browser reloads
    enriched_cits = [dict(c, provider_used=provider_used) for c in citations]

    if db_ready:
        if not session_id:
            sess = create_chat_session(
                user_email=user_email,
                role_tier=active_role,
                title=masked_user_text[:55],
            )
            session_id = sess["id"]
            st.session_state["active_chat_session_by_role"][role_key] = session_id
            st.session_state[f"session_picker_{active_role}"] = session_id
        else:
            existing = fetch_chat_messages(session_id, limit=1)
            if not existing:
                update_chat_session_title(session_id, masked_user_text[:55])
            else:
                try:
                    from services.supabase_client import touch_chat_session

                    touch_chat_session(session_id)
                except Exception:
                    pass

        insert_chat_message(
            session_id=session_id,
            sender="user",
            content=masked_user_text,
        )
        msg_row = insert_chat_message(
            session_id=session_id,
            sender="assistant",
            content=assistant_text,
            citations_json=enriched_cits,
            confidence=confidence,
            tokens_used=tokens_used,
            latency_ms=latency_ms,
        )
        if msg_row.get("id"):
            st.session_state.setdefault("msg_provider_map", {})[msg_row["id"]] = provider_used
        return session_id

    local_store = st.session_state.setdefault("local_chat_messages_by_role", {})
    msgs = local_store.setdefault(role_key, [])
    msgs.append({"sender": "user", "content": masked_user_text})
    msgs.append(
        {
            "sender": "assistant",
            "content": assistant_text,
            "citations_json": enriched_cits,
            "confidence": confidence,
            "tokens_used": tokens_used,
            "latency_ms": latency_ms,
            "provider_used": provider_used,
        }
    )
    return None


_TURN_TOKEN_BUDGET = 1500


def _render_ai_usage_bar_html(
    tokens_used: int = 0,
    *,
    budget: int = _TURN_TOKEN_BUDGET,
    streaming: bool = False,
    is_guide: bool = False,
    model_hint: str = "",
    out_cap: int = 300,
) -> str:
    """Build a compact inline AI Usage pill with a mini progress bar."""
    if streaming:
        hint = f" · {html.escape(model_hint)}" if model_hint else ""
        return (
            '<div class="tc-ai-usage-wrap">'
            '<span class="tc-ai-usage-label">AI Usage</span>'
            '<div class="tc-ai-usage-track"><div class="tc-ai-usage-fill-live"></div></div>'
            f'<span class="tc-ai-usage-meta">Streaming{hint} · {out_cap} out cap</span>'
            "</div>"
        )

    tok = max(0, int(tokens_used or 0))
    if tok == 0:
        tag = "Guide · 0 tok" if is_guide else "Cached · 0% used"
        return (
            '<div class="tc-ai-usage-wrap">'
            '<span class="tc-ai-usage-label">AI Usage</span>'
            '<div class="tc-ai-usage-track"><div class="tc-ai-usage-fill tc-usage-low" style="width:0%;"></div></div>'
            f'<span class="tc-ai-usage-meta" style="color:#047857; font-weight:600;">0 / {budget:,} tok ({tag})</span>'
            "</div>"
        )

    raw_pct = min(100, round((tok / max(1, budget)) * 100))
    bar_w = max(5, raw_pct)
    cls = "tc-usage-low" if raw_pct < 45 else ("tc-usage-high" if raw_pct >= 80 else "")
    return (
        '<div class="tc-ai-usage-wrap">'
        '<span class="tc-ai-usage-label">AI Usage</span>'
        f'<div class="tc-ai-usage-track"><div class="tc-ai-usage-fill {cls}" style="width:{bar_w}%;"></div></div>'
        f'<span class="tc-ai-usage-meta">{tok:,} / {budget:,} tok ({raw_pct}%)</span>'
        "</div>"
    )


def _stylize_inline_citations(md_text: str) -> str:
    """Normalize Markdown bullets, bold spans, and tables, and stylize [1], [2] citation chips."""
    text = (md_text or "").replace("\r\n", "\n")
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    # Expand inline unicode bullets collapsed on one line onto separate Markdown lines
    text = re.sub(r"(?<=[^\n])\s+•\s+", "\n- ", text)
    # Convert line-leading unicode bullets (e.g. '  • **CMR-1...**') into proper Markdown lists
    text = re.sub(r"(?m)^(\s*)•\s+", lambda m: ("  - " if len(m.group(1)) > 0 else "- "), text)
    # Remove stray whitespace inside **bold** markers so Markdown never leaves raw asterisks
    text = re.sub(r"\*\*\s+([^\*\n]+?)\s*\*\*", r"**\1**", text)
    text = re.sub(r"\*\*([^\*\n]+?)\s+\*\*", r"**\1**", text)
    # Ensure a blank line before a list or Markdown table so CommonMark parses them properly
    text = re.sub(r"(?m)([^\n])\n(- |\* |\d+\. |\|)", r"\1\n\n\2", text)
    return re.sub(
        r"\[(\d+)\]",
        r'<span class="tc-cite-chip">[\1]</span>',
        text,
    )


def _render_saved_message(msg: dict[str, Any], idx: int) -> None:
    """Render a single persisted user or assistant message in Claude-style editorial layout."""
    if msg.get("sender") == "user":
        st.markdown(
            f'<div class="tc-chat-user-wrap"><div class="tc-chat-user">{html.escape(msg.get("content", ""))}</div></div>',
            unsafe_allow_html=True,
        )
        return

    cits = msg.get("citations_json") or []
    conf = msg.get("confidence") or "Medium"
    tok = int(msg.get("tokens_used") or 0)
    lat_s = (int(msg.get("latency_ms") or 0)) / 1000.0
    content = msg.get("content") or ""
    msg_id = msg.get("id", f"local_{idx}")
    default_provider = "Groq" if conf == "General Financial" else "Synapse AI"
    provider_used = (
        msg.get("provider_used")
        or (cits[0].get("provider_used") if cits else None)
        or st.session_state.get("msg_provider_map", {}).get(msg_id)
        or default_provider
    )

    # Distinct refined callout cards for RoleShield blocks & Out-of-Scope KB refusals
    if conf == "RoleShield Blocked":
        st.markdown(
            f"""
            <div class="tc-callout-roleshield">
                <div style="margin-bottom:6px;">
                    <span class="tc-pill tc-pill-red">Blocked by RoleShield (Audit Logged)</span>
                    <span class="tc-pill tc-pill-teal">0 Answer Tokens</span>
                </div>
                <div style="font-size:0.93rem; line-height:1.58;">{html.escape(content.replace('**Blocked by RoleShield (Audit Logged):**', '').strip())}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    if conf == "PII Blocked":
        st.markdown(
            f"""
            <div class="tc-callout-roleshield">
                <div style="margin-bottom:6px;">
                    <span class="tc-pill tc-pill-red">Blocked by GuardLLM</span>
                    <span class="tc-pill tc-pill-teal">0 Tokens</span>
                </div>
                <div style="font-size:0.93rem; line-height:1.58;">{html.escape(content)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    if conf in ("Out of Scope", "Low") and not cits:
        st.markdown(
            f"""
            <div class="tc-callout-oos">
                <div style="margin-bottom:6px;">
                    <span class="tc-pill tc-pill-navy">Out of Scope</span>
                    <span class="tc-pill tc-pill-teal">KB Gate · 0 Answer Tokens</span>
                </div>
                <div style="font-size:0.93rem; line-height:1.6;">{html.escape(content)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    # Editorial Assistant Card (Claude-inspired)
    all_approved = bool(cits) and all(c.get("doc_status") == "Approved" for c in cits)
    if conf == "Guide":
        badge_cls = "tc-pill-green"
        approval_label = "Synapse AI Guide"
        footer_parts = [approval_label]
    elif conf == "General Financial":
        badge_cls = "tc-pill-amber"
        approval_label = "General Financial Intelligence · Verify Against Internal CIBIL Policy"
        footer_parts = ["General Financial Intelligence", provider_used]
    elif all_approved:
        badge_cls = "tc-pill-green"
        approval_label = "Owner Approved · Internal CIBIL KB"
        footer_parts = [approval_label, f"Confidence: {conf}", provider_used]
    else:
        badge_cls = "tc-pill-amber"
        approval_label = "Includes Docs Under Review · Internal CIBIL KB"
        footer_parts = [approval_label, f"Confidence: {conf}", provider_used]

    if lat_s > 0:
        footer_parts.append(f"{lat_s:.1f}s")
    footer_text = " · ".join(footer_parts)

    styled_md = _stylize_inline_citations(content)
    tier2_notice_html = (
        '<div class="tc-tier2-notice">'
        '<strong>External Credit &amp; Banking Intelligence:</strong> Not sourced from internal TransUnion CIBIL documents. '
        'Verify product-specific rules against approved internal docs before sharing externally.'
        '</div>'
        if conf == "General Financial"
        else ""
    )
    with st.container(border=True):
        st.markdown(
            f"""
            <div class="tc-assistant-header">
                <div style="display:flex; align-items:center; gap:9px;">
                    {_tu_badge_html(28)}
                    <strong style="color:#063B5C; font-size:0.92rem;">Synapse AI</strong>
                </div>
                <span class="tc-pill {badge_cls}" style="margin:0;">{html.escape(approval_label)}</span>
            </div>
            {tier2_notice_html}
            """,
            unsafe_allow_html=True,
        )
        st.markdown(styled_md, unsafe_allow_html=True)

        foot_l, foot_r = st.columns([5, 1])
        with foot_l:
            usage_bar = _render_ai_usage_bar_html(
                tok,
                is_guide=(conf == "Guide"),
            )
            st.markdown(
                f'<div class="tc-assistant-footer"><span>{html.escape(footer_text)}</span>{usage_bar}</div>',
                unsafe_allow_html=True,
            )
        with foot_r:
            with st.popover("Copy", icon=":material/content_copy:", width="stretch"):
                st.caption("Copy clean response text:")
                st.code(content, language=None)


def _stream_and_persist_turn(
    *,
    raw_query: str,
    active_role: str,
    user_email: str,
    guard_mode: str,
    db_ready: bool,
    session_id: str | None,
    history: list[dict[str, Any]],
    guard_banner_slot: Any = None,
    src_rail_slot: Any = None,
    welcome_slot: Any = None,
) -> None:
    """Run 3-step verified pipeline with pulsing-dots transition, stream in place, and persist."""
    if welcome_slot is not None:
        welcome_slot.empty()
    t_start = time.perf_counter()

    # Gate 0: Greeting short-circuit (0 tokens)
    if not history and ai_client.is_greeting_query(raw_query):
        insert_audit_log(
            user_email=user_email,
            user_role=active_role,
            action_type="GREETING_SHORTCIRCUIT",
            masked_input=raw_query.strip()[:120],
            details="Greeting short-circuit · 0 tokens",
            latency_ms=1,
        )
        _persist_turn(
            db_ready=db_ready,
            user_email=user_email,
            active_role=active_role,
            session_id=session_id,
            masked_user_text=raw_query.strip(),
            assistant_text=ai_client.GREETING_RESPONSE,
            citations=[],
            confidence="Guide",
            tokens_used=0,
            latency_ms=1,
            provider_used="Synapse Guide",
        )
        _render_saved_message({"sender": "user", "content": raw_query.strip()}, 0)
        _render_saved_message(
            {
                "sender": "assistant",
                "content": ai_client.GREETING_RESPONSE,
                "citations_json": [],
                "confidence": "Guide",
                "tokens_used": 0,
                "latency_ms": 1,
                "provider_used": "Synapse Guide",
            },
            1,
        )
        return

    # Render user bubble + single assistant card with pulsing TransUnion-teal dots immediately
    user_bubble_slot = st.empty()
    user_bubble_slot.markdown(
        f'<div class="tc-chat-user-wrap"><div class="tc-chat-user">{html.escape(raw_query.strip())}</div></div>',
        unsafe_allow_html=True,
    )

    def _header_markup(pill_html: str) -> str:
        return (
            '<div class="tc-assistant-header">'
            '<div style="display:flex; align-items:center; gap:9px;">'
            f'{_tu_badge_html(28)}'
            '<strong style="color:#063B5C; font-size:0.92rem;">Synapse AI</strong>'
            '</div>'
            f'{pill_html}'
            '</div>'
        )

    tier2_pill_html = '<span class="tc-pill tc-pill-amber" style="margin:0;">General Financial Intelligence · Verify Against Internal CIBIL Policy</span>'
    tier1_pill_html = '<span class="tc-pill tc-pill-green" style="margin:0;">Owner Approved · Internal CIBIL KB</span>'
    verifying_pill_html = '<span class="tc-pill tc-pill-teal" style="margin:0;">Verifying...</span>'
    oos_pill_html = '<span class="tc-pill tc-pill-navy" style="margin:0;">Out of Scope</span>'
    tier2_notice_markup = (
        '<div class="tc-tier2-notice">'
        '<strong>External Credit &amp; Banking Intelligence:</strong> Not sourced from internal TransUnion CIBIL documents. '
        'Verify product-specific rules against approved internal docs before sharing externally.'
        '</div>'
    )

    live_card_slot = st.empty()
    with live_card_slot.container(border=True):
        live_header_slot = st.empty()
        live_header_slot.markdown(_header_markup(verifying_pill_html), unsafe_allow_html=True)
        live_notice_slot = st.empty()
        live_usage_slot = st.empty()
        live_body_slot = st.empty()
        live_body_slot.markdown(
            render_typing_indicator_html("Verifying with GuardLLM & RoleShield..."),
            unsafe_allow_html=True,
        )
        live_footer_slot = st.empty()

        # Step 1: GuardLLM deterministic regex check (0 LLM tokens)
        guard = guardllm.check_input(
            raw_query,
            mode=guard_mode,
            user_email=user_email,
            user_role=active_role,
            log_event=True,
        )
        user_bubble_slot.markdown(
            f'<div class="tc-chat-user-wrap"><div class="tc-chat-user">{html.escape(guard.masked_text)}</div></div>',
            unsafe_allow_html=True,
        )
        if guard.had_pii:
            st.session_state["last_guard_banner"] = (
                ("blocked", guard.message) if not guard.allowed else ("masked", guard.message)
            )
            if guard_banner_slot is not None:
                cls = "tc-guard-blocked" if not guard.allowed else "tc-guard-masked"
                guard_banner_slot.markdown(
                    f'<div class="{cls}">{html.escape(guard.message)}</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.session_state.pop("last_guard_banner", None)
            if guard_banner_slot is not None:
                guard_banner_slot.empty()

        if not guard.allowed:
            _persist_turn(
                db_ready=db_ready,
                user_email=user_email,
                active_role=active_role,
                session_id=session_id,
                masked_user_text=guard.masked_text,
                assistant_text=guard.message,
                citations=[],
                confidence="PII Blocked",
                tokens_used=0,
                latency_ms=guard.latency_ms,
                provider_used="GuardLLM",
            )
            live_card_slot.markdown(
                f"""
                <div class="tc-callout-roleshield">
                    <div style="margin-bottom:6px;">
                        <span class="tc-pill tc-pill-red">Blocked by GuardLLM</span>
                        <span class="tc-pill tc-pill-teal">0 Tokens</span>
                    </div>
                    <div style="font-size:0.93rem; line-height:1.58;">{html.escape(guard.message)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            return

        # Step 2: Conditional rewrite + RoleShield + Hybrid pgvector Retrieval
        live_body_slot.markdown(
            render_typing_indicator_html("Checking RoleShield & Enterprise KB..."),
            unsafe_allow_html=True,
        )
        search_query, rewrite_tokens = ai_client.rewrite_followup_query(
            guard.masked_text, history, provider="groq"
        )
        slide_ref = (
            ai_client.extract_slide_or_page_ref(guard.masked_text)
            or ai_client.extract_slide_or_page_ref(search_query)
        )

        roleshield_reason = ""
        if (RESTRICTED_API_RE.search(guard.masked_text) or RESTRICTED_API_RE.search(search_query)) and not is_role_allowed("BACKEND_API", active_role):
            roleshield_reason = "Restricted technical endpoint specifications ([BACKEND_API]) are limited to Technical / Admin roles."
        elif (RESTRICTED_ALGO_RE.search(guard.masked_text) or RESTRICTED_ALGO_RE.search(search_query)) and not is_role_allowed("INTERNAL_ALGO", active_role):
            roleshield_reason = "Proprietary scoring algorithms ([INTERNAL_ALGO]) are restricted to Product, Analytics, and Technical roles."
        elif slide_ref is not None and check_restricted_slide_exists(slide_ref, doc_hint=search_query, active_role=active_role):
            roleshield_reason = f"Slide/Page {slide_ref} contains restricted content not authorized for the {active_role} role."

        q_vec = embed_query(search_query)
        if not roleshield_reason and check_restricted_match_exists(q_vec, active_role=active_role):
            roleshield_reason = f"The matching section is restricted and not authorized for the {active_role} role."

        if roleshield_reason:
            total_ms = int((time.perf_counter() - t_start) * 1000)
            insert_audit_log(
                user_email=user_email,
                user_role=active_role,
                action_type="ROLESHIELD_BLOCK",
                masked_input=guard.masked_text[:300],
                details=f"Blocked by RoleShield · 0 answer tokens ({active_role})",
                latency_ms=total_ms,
            )
            _persist_turn(
                db_ready=db_ready,
                user_email=user_email,
                active_role=active_role,
                session_id=session_id,
                masked_user_text=guard.masked_text,
                assistant_text=f"**Blocked by RoleShield (Audit Logged):** {roleshield_reason}",
                citations=[],
                confidence="RoleShield Blocked",
                tokens_used=rewrite_tokens,
                latency_ms=total_ms,
                provider_used="RoleShield",
            )
            live_card_slot.markdown(
                f"""
                <div class="tc-callout-roleshield">
                    <div style="margin-bottom:6px;">
                        <span class="tc-pill tc-pill-red">Blocked by RoleShield (Audit Logged)</span>
                        <span class="tc-pill tc-pill-teal">0 Answer Tokens</span>
                    </div>
                    <div style="font-size:0.93rem; line-height:1.58;">{html.escape(roleshield_reason)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            return

        chunks = match_documents_hybrid_rls(
            search_query, q_vec, match_count=6, active_role=active_role
        )
        if slide_ref is not None:
            slide_chunks = _fetch_specific_slide_chunks(slide_ref, search_query)
            existing_ids = {str(c.get("chunk_id")) for c in chunks}
            for sc in slide_chunks:
                if str(sc.get("chunk_id")) not in existing_ids:
                    chunks.insert(0, sc)

        route_tier, relevant_chunks = ai_client.route_query_tier(
            search_query, chunks, history=history, raw_query=guard.masked_text
        )

        if route_tier == 3:
            total_ms = int((time.perf_counter() - t_start) * 1000)
            insert_audit_log(
                user_email=user_email,
                user_role=active_role,
                action_type="KB_GATE_BLOCK",
                masked_input=guard.masked_text[:300],
                details="Tier 3 Off-Topic Refusal · 0 answer tokens",
                latency_ms=total_ms,
            )
            _persist_turn(
                db_ready=db_ready,
                user_email=user_email,
                active_role=active_role,
                session_id=session_id,
                masked_user_text=guard.masked_text,
                assistant_text=ai_client.OFF_TOPIC_REFUSAL_MESSAGE,
                citations=[],
                confidence="Out of Scope",
                tokens_used=rewrite_tokens,
                latency_ms=total_ms,
                provider_used="KB Gate",
            )
            live_card_slot.markdown(
                f"""
                <div class="tc-callout-oos">
                    <div style="margin-bottom:6px;">
                        <span class="tc-pill tc-pill-navy">Out of Scope</span>
                        <span class="tc-pill tc-pill-teal">KB Gate · 0 Answer Tokens</span>
                    </div>
                    <div style="font-size:0.93rem; line-height:1.6;">{html.escape(ai_client.OFF_TOPIC_REFUSAL_MESSAGE)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            return

        if not ai_client.is_configured():
            live_card_slot.error("Synapse AI service is not configured yet.")
            return

        # Step 3: Transition smoothly from pulsing dots to live streaming in the exact same slot
        stream_meta: dict[str, Any] = {}
        is_tier2 = route_tier == 2
        stream_pill = tier2_pill_html if is_tier2 else tier1_pill_html
        stream_model_tier = "primary" if is_tier2 else "fast"
        stream_out_cap = 700 if is_tier2 else 300

        live_header_slot.markdown(_header_markup(stream_pill), unsafe_allow_html=True)
        if is_tier2:
            live_notice_slot.markdown(tier2_notice_markup, unsafe_allow_html=True)
        live_usage_slot.markdown(
            _render_ai_usage_bar_html(
                streaming=True,
                model_hint=ai_client.get_model_id(stream_model_tier),
                out_cap=stream_out_cap,
            ),
            unsafe_allow_html=True,
        )

        try:
            with live_body_slot.container():
                if is_tier2:
                    raw_streamed = st.write_stream(
                        ai_client.stream_financial_answer(
                            search_query,
                            history=history,
                            user_role=active_role,
                            meta_out=stream_meta,
                        )
                    )
                else:
                    raw_streamed = st.write_stream(
                        ai_client.stream_answer(
                            search_query,
                            relevant_chunks,
                            history=history,
                            user_role=active_role,
                            meta_out=stream_meta,
                        )
                    )
        except Exception as exc:
            live_body_slot.error(f"Synapse AI (Groq) failed to generate a response: {exc}")
            return

        if is_tier2:
            finalized = stream_meta.get("cached_result") or stream_meta.get("finalized_result") or {
                "answer": str(raw_streamed or ""),
                "citations": [],
                "confidence": "General Financial",
                "refused": False,
                "tokens_used": int(stream_meta.get("tokens_used", 0)),
                "cached": bool(stream_meta.get("cached", False)),
                "provider_used": str(stream_meta.get("provider_used", "Groq")),
            }
        else:
            finalized = (
                stream_meta.get("cached_result")
                or stream_meta.get("finalized_result")
                or ai_client.finalize_qa_answer(
                    search_query,
                    str(raw_streamed or ""),
                    stream_meta.get("ordered_chunks") or relevant_chunks,
                    latency_ms=int((time.perf_counter() - t_start) * 1000),
                    tokens_used=int(stream_meta.get("tokens_used", 0)),
                    cached=bool(stream_meta.get("cached", False)),
                    model_id=str(stream_meta.get("model", "")),
                    provider_used=str(stream_meta.get("provider_used", "Groq")),
                )
            )
            if finalized.get("refused"):
                if ai_client.is_financial_domain_query(guard.masked_text):
                    is_tier2 = True
                    tier1_tokens = int(finalized.get("tokens_used", 0))
                    live_header_slot.markdown(_header_markup(tier2_pill_html), unsafe_allow_html=True)
                    live_notice_slot.markdown(tier2_notice_markup, unsafe_allow_html=True)
                    live_usage_slot.markdown(
                        _render_ai_usage_bar_html(
                            streaming=True,
                            model_hint=ai_client.get_model_id("primary"),
                            out_cap=700,
                        ),
                        unsafe_allow_html=True,
                    )
                    fin_meta: dict[str, Any] = {}
                    with live_body_slot.container():
                        fin_streamed = st.write_stream(
                            ai_client.stream_financial_answer(
                                guard.masked_text,
                                history=history,
                                user_role=active_role,
                                meta_out=fin_meta,
                            )
                        )
                    finalized = fin_meta.get("cached_result") or fin_meta.get("finalized_result") or {
                        "answer": str(fin_streamed or ""),
                        "citations": [],
                        "confidence": "General Financial",
                        "refused": False,
                        "tokens_used": int(fin_meta.get("tokens_used", 0)),
                        "cached": bool(fin_meta.get("cached", False)),
                        "provider_used": str(fin_meta.get("provider_used", "Groq")),
                    }
                    finalized = dict(finalized, tokens_used=tier1_tokens + int(finalized.get("tokens_used", 0)))
                else:
                    live_header_slot.markdown(_header_markup(oos_pill_html), unsafe_allow_html=True)

        total_ms = int((time.perf_counter() - t_start) * 1000)
        total_tokens = rewrite_tokens + int(finalized.get("tokens_used", 0))
        provider_used = str(finalized.get("provider_used", "Groq"))
        lat_s = total_ms / 1000.0

        # Render final formatted markdown + inline citations, AI Usage bar, and Copy popover cleanly in place
        live_body_slot.markdown(_stylize_inline_citations(finalized["answer"]), unsafe_allow_html=True)
        live_usage_slot.empty()

        cits = finalized["citations"]
        if is_tier2:
            footer_label = f"General Financial Intelligence · {provider_used} · {lat_s:.1f}s"
        else:
            all_ok = bool(cits) and all(c.get("doc_status") == "Approved" for c in cits)
            lbl = "Owner Approved · Internal CIBIL KB" if all_ok else "Includes Docs Under Review · Internal CIBIL KB"
            footer_label = f"{lbl} · Confidence: {finalized['confidence']} · {provider_used} · {lat_s:.1f}s"

        with live_footer_slot.container():
            fl, fr = st.columns([5, 1])
            with fl:
                bar_html = _render_ai_usage_bar_html(total_tokens)
                st.markdown(
                    f'<div class="tc-assistant-footer"><span>{html.escape(footer_label)}</span>{bar_html}</div>',
                    unsafe_allow_html=True,
                )
            with fr:
                with st.popover("Copy", icon=":material/content_copy:", width="stretch"):
                    st.caption("Copy clean response text:")
                    st.code(finalized["answer"], language=None)

    token_note = (
        f"Cached · {rewrite_tokens} tokens"
        if finalized.get("cached")
        else f"Tokens used: {total_tokens}"
    )
    tier_note = "Tier 2 General Financial" if is_tier2 else f"{len(cits)} cited source(s)"
    insert_audit_log(
        user_email=user_email,
        user_role=active_role,
        action_type="SEARCH",
        masked_input=guard.masked_text[:300],
        details=f"Engine: {provider_used} · {token_note} · {tier_note} [Confidence: {finalized['confidence']}]",
        latency_ms=total_ms,
    )

    _persist_turn(
        db_ready=db_ready,
        user_email=user_email,
        active_role=active_role,
        session_id=session_id,
        masked_user_text=guard.masked_text,
        assistant_text=finalized["answer"],
        citations=cits,
        confidence="Out of Scope" if finalized.get("refused") else finalized["confidence"],
        tokens_used=total_tokens,
        latency_ms=total_ms,
        provider_used=provider_used,
    )

    # Update Cited Sources rail smoothly in place without any page/fragment rerun
    if src_rail_slot is not None:
        if cits:
            with src_rail_slot.container():
                _render_sources_rail(cits, key_prefix="live")
        else:
            src_rail_slot.empty()
    elif cits:
        with st.expander(f"Cited Sources ({len(cits)})", expanded=True):
            for cit in cits:
                st.markdown(
                    f"**[{cit['source_num']}] {html.escape(str(cit.get('doc_title', '')))}** "
                    f"({html.escape(str(cit.get('doc_version', '')))}) · Slide/Page {cit.get('page_or_slide')}"
                )


def _render_sources_rail(citations: list[dict[str, Any]], key_prefix: str = "hist") -> None:
    """Render the sticky Cited Sources Inspector rail."""
    st.markdown('<div class="tc-sources-sticky">', unsafe_allow_html=True)
    st.markdown(f"#### Cited Sources ({len(citations)})")
    for cit in citations:
        tag = cit.get("section_tag", "GENERAL")
        tag_badge = (
            f'<span class="tc-pill tc-pill-amber">{html.escape(tag)}</span>'
            if tag != "GENERAL"
            else '<span class="tc-pill tc-pill-teal">GENERAL</span>'
        )
        status_badge = (
            '<span class="tc-pill tc-pill-green">Approved</span>'
            if cit.get("doc_status") == "Approved"
            else f'<span class="tc-pill tc-pill-amber">{html.escape(str(cit.get("doc_status", "")))}</span>'
        )
        sim = float(cit.get("similarity", 0.0))
        sim_pct = max(12, min(100, int(round(sim * 100))))

        st.markdown(
            f"""
            <div class="tc-source-card">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                    <span class="tc-pill tc-pill-navy">[{cit['source_num']}] Slide/Page {cit['page_or_slide']}</span>
                    <span style="font-size:0.74rem; color:#64748B; font-weight:600;">{sim_pct}% relevance</span>
                </div>
                <div class="tc-rel-track"><div class="tc-rel-fill" style="width:{sim_pct}%;"></div></div>
                <div style="font-weight:700; color:#063B5C; font-size:0.94rem;">
                    {html.escape(str(cit['doc_title']))} · {html.escape(str(cit['doc_version']))}
                </div>
                <div style="font-size:0.8rem; color:#475569; margin:4px 0 6px 0;">
                    Owner: <strong>{html.escape(str(cit['owner_name']))}</strong>
                </div>
                <div>{tag_badge}{status_badge}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        raw_content = cit.get("content") or ""
        display_excerpt = (
            raw_content.split("\n", 1)[1]
            if raw_content.startswith("[Doc:") and "\n" in raw_content
            else raw_content
        )
        with st.expander(f"View exact excerpt [{cit['source_num']}]"):
            st.write(display_excerpt)
        if cit.get("document_id"):
            if st.button(
                f"Open Live View (Slide/Page {cit['page_or_slide']})",
                key=f"open_live_src_{key_prefix}_{cit['source_num']}_{cit.get('document_id')}_{cit.get('page_or_slide')}",
                icon=":material/visibility:",
                width="stretch",
            ):
                st.session_state["roleshield_selected_doc_id"] = cit["document_id"]
                st.session_state["roleshield_selected_page"] = int(cit.get("page_or_slide") or 1)
                st.session_state["active_nav"] = "roleshield"
                st.rerun(scope="app")
    st.markdown("</div>", unsafe_allow_html=True)


def _build_session_label_map(sessions: list[dict[str, Any]]) -> dict[Any, str]:
    """Build collision-free dropdown labels even when multiple sessions share a title."""
    counts: dict[str, int] = {}
    out: dict[Any, str] = {}
    for s in sessions:
        base = str(s.get("title") or "New Chat").strip() or "New Chat"
        n = counts.get(base, 0) + 1
        counts[base] = n
        out[s["id"]] = base if n == 1 else f"{base} ({n})"
    return out


def _on_pick_session(picker_key: str, role_key: str, sync_key: str | None = None) -> None:
    chosen = st.session_state.get(picker_key)
    st.session_state["active_chat_session_by_role"][role_key] = chosen
    if sync_key:
        st.session_state[sync_key] = chosen


def _on_new_chat(
    *,
    db_ready: bool,
    user_email: str,
    active_role: str,
    role_key: str,
) -> None:
    if db_ready:
        new_sess = create_chat_session(user_email, active_role, title="New Chat")
        st.session_state["active_chat_session_by_role"][role_key] = new_sess["id"]
        st.session_state[f"session_picker_{active_role}"] = new_sess["id"]
        st.session_state.pop(f"welcome_sess_{active_role}", None)
    else:
        st.session_state.setdefault("local_chat_messages_by_role", {})[role_key] = []
    st.session_state.pop("last_guard_banner", None)


@st.fragment
def _render_search_fragment(active_role: str, user_email: str, guard_mode: str) -> None:
    """Isolated Synapse AI Chat fragment — never flickers top header or sidebar."""
    db_ready, sessions, selected_id, messages = _get_role_chat_state(user_email, active_role)
    role_key = f"{user_email}::{active_role}"
    engine_label = "Groq Fast"

    latest_citations: list[dict[str, Any]] = []
    for m in reversed(messages):
        if m.get("sender") == "assistant":
            latest_citations = m.get("citations_json") or []
            break

    guard_banner_slot = st.empty()
    banner = st.session_state.get("last_guard_banner")
    if banner:
        kind, b_msg = banner
        if kind == "blocked":
            guard_banner_slot.markdown(
                f'<div class="tc-guard-blocked">{html.escape(b_msg)}</div>',
                unsafe_allow_html=True,
            )
        else:
            guard_banner_slot.markdown(
                f'<div class="tc-guard-masked">{html.escape(b_msg)}</div>',
                unsafe_allow_html=True,
            )

    pending_prompt = st.session_state.pop("pending_starter_prompt", None)
    had_welcome_view = not messages and not pending_prompt
    src_rail_slot = None
    welcome_slot = None

    # Empty Chat State: spacious centered Claude-style welcome (Sources rail hidden)
    if had_welcome_view:
        welcome_slot = st.empty()
        with welcome_slot.container():
            if db_ready and sessions:
                other_sessions = [s for s in sessions if s["id"] != selected_id]
                if other_sessions:
                    top_l, _ = st.columns([4, 1], gap="small")
                    with top_l:
                        options = [selected_id] + [s["id"] for s in other_sessions]
                        label_map = _build_session_label_map(other_sessions)
                        label_map = {sid: f"Recent: {lbl}" for sid, lbl in label_map.items()}
                        label_map[selected_id] = "New Chat"
                        w_key = f"welcome_sess_{active_role}"
                        if st.session_state.get(w_key) not in options:
                            st.session_state[w_key] = selected_id
                        st.selectbox(
                            "Recent Chats",
                            options,
                            format_func=lambda sid: label_map.get(sid, "Chat"),
                            key=w_key,
                            on_change=_on_pick_session,
                            args=(w_key, role_key, f"session_picker_{active_role}"),
                            label_visibility="collapsed",
                        )

            st.markdown(
                f"""
                <div class="tc-welcome-wrap">
                    <div style="margin-bottom:10px;">{_tu_badge_html(48)}</div>
                    <div class="tc-search-hero-title">Ask CIBIL Enterprise Knowledge</div>
                    <div style="margin-top:8px;">
                        <span class="tc-pill tc-pill-teal">{html.escape(active_role)} · {html.escape(engine_label)}</span>
                        <span class="tc-pill tc-pill-green">GuardLLM ({html.escape(guard_mode)})</span>
                        <span class="tc-pill tc-pill-navy">RoleShield Active</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            _, starter_area, _ = st.columns([0.08, 0.84, 0.08])
            with starter_area:
                s_cols = st.columns(3, gap="medium")
                for idx, (category, title, prompt_text) in enumerate(DEMO_STARTERS):
                    with s_cols[idx]:
                        if st.button(
                            f"**{category}**\n\n{title}",
                            key=f"starter_chip_{idx}",
                            width="stretch",
                        ):
                            st.session_state["pending_starter_prompt"] = prompt_text
                            rerun_fragment()

        live_turn_slot = st.container()
    else:
        # Top compact chat bar
        tb1, tb2, tb3 = st.columns([3.4, 1.3, 1.2], gap="small")
        with tb1:
            if db_ready and sessions:
                options = [s["id"] for s in sessions]
                if selected_id not in options:
                    options = [None] + options  # type: ignore[list-item]
                label_map = _build_session_label_map(sessions)
                label_map[None] = "New Chat (Unsaved)"  # type: ignore[index]
                p_key = f"session_picker_{active_role}"
                if st.session_state.get(p_key) not in options:
                    st.session_state[p_key] = selected_id
                st.selectbox(
                    "Recent Chats",
                    options,
                    format_func=lambda sid: label_map.get(sid, "Chat"),
                    key=p_key,
                    on_change=_on_pick_session,
                    args=(p_key, role_key, None),
                    label_visibility="collapsed",
                )
            else:
                st.markdown(
                    f'<span class="tc-pill tc-pill-teal">{html.escape(active_role)} · {html.escape(engine_label)}</span>',
                    unsafe_allow_html=True,
                )
        with tb2:
            st.button(
                "+ New Chat",
                key=f"new_chat_btn_{active_role}",
                icon=":material/add_comment:",
                on_click=_on_new_chat,
                kwargs={
                    "db_ready": db_ready,
                    "user_email": user_email,
                    "active_role": active_role,
                    "role_key": role_key,
                },
                width="stretch",
            )
        with tb3:
            show_sources = True
            if latest_citations:
                show_sources = st.toggle(
                    f"Sources ({len(latest_citations)})",
                    value=True,
                    key=f"show_sources_{active_role}",
                )
            else:
                show_sources = False

        # Active Chat Canvas: 68% Editorial Chat / 32% Sticky Sources Inspector
        if show_sources and latest_citations:
            chat_col, src_col = st.columns([0.68, 0.32], gap="large")
            src_rail_slot = src_col.empty()
            with src_rail_slot.container():
                _render_sources_rail(latest_citations)
        else:
            _, chat_col, _ = st.columns([0.08, 0.84, 0.08])

        with chat_col:
            for idx, msg in enumerate(messages):
                _render_saved_message(msg, idx)
            live_turn_slot = st.container()

    if pending_prompt:
        with live_turn_slot:
            _stream_and_persist_turn(
                raw_query=pending_prompt,
                active_role=active_role,
                user_email=user_email,
                guard_mode=guard_mode,
                db_ready=db_ready,
                session_id=selected_id,
                history=messages,
                guard_banner_slot=guard_banner_slot,
                src_rail_slot=src_rail_slot,
                welcome_slot=welcome_slot,
            )

    # Single pinned bottom composer outside st.columns (never unmounts between turns)
    placeholder = (
        f"Ask a follow-up or new question as {active_role}..."
        if messages
        else f"Ask a CIBIL policy, product, or compliance question as {active_role}..."
    )
    user_prompt = st.chat_input(
        placeholder,
        key=f"synapse_chat_input_{active_role}",
    )
    st.markdown(
        '<div class="tc-composer-trust">Protected by GuardLLM (Zero PII Stored) · RoleShield Active · Powered by Bloomfire Synapse AI</div>',
        unsafe_allow_html=True,
    )
    if user_prompt and user_prompt.strip():
        with live_turn_slot:
            _stream_and_persist_turn(
                raw_query=user_prompt.strip(),
                active_role=active_role,
                user_email=user_email,
                guard_mode=guard_mode,
                db_ready=db_ready,
                session_id=selected_id,
                history=messages,
                guard_banner_slot=guard_banner_slot,
                src_rail_slot=src_rail_slot,
                welcome_slot=welcome_slot,
            )


def render_search_tab(active_role: str, user_email: str, guard_mode: str) -> None:
    """Render Claude-inspired TransUnion CIBIL streaming chat interface."""
    _render_search_fragment(active_role, user_email, guard_mode)
