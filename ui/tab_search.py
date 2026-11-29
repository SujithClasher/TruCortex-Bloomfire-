"""View 1: Claude-Inspired TransUnion CIBIL Multi-Turn Streaming Chat (GuardLLM + RoleShield)."""

from __future__ import annotations

import html
import re
import time
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from services import ai_client, guardllm
from services.embeddings import embed_query
from services.roleshield import (
    build_role_safe_file,
    inspect_docx_blocks,
    inspect_pdf_pages,
    inspect_pptx_slides,
    inspect_text_blocks,
    inspect_xlsx_sheets,
    is_role_allowed,
    render_pdf_page_png,
    safe_download_filename,
)
from services.supabase_client import (
    chat_tables_ready,
    check_restricted_match_exists,
    check_restricted_slide_exists,
    create_chat_session,
    download_bytes,
    fetch_chat_messages,
    fetch_chat_sessions,
    fetch_document_chunks,
    fetch_documents,
    get_active_token,
    get_client,
    insert_audit_log,
    insert_chat_message,
    match_documents_hybrid_rls,
    update_chat_session_title,
)
from ui.icons import svg_icon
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


def _scroll_chat_to_bottom(nonce: str | int, *, watch_stream: bool = False) -> None:
    """Smoothly scroll the chat viewport to the latest message and follow live token streaming."""
    safe_nonce = re.sub(r"[^A-Za-z0-9_-]", "", str(nonce)) or "scroll"
    watch_js = "true" if watch_stream else "false"
    html_payload = f"""
        <div id="tc-scroll-exec-{safe_nonce}" style="display:none;height:0;margin:0;padding:0;"></div>
        <script>
        (function() {{
            try {{
                if (typeof window.__tcAutoScrollCleanup === 'function') {{
                    try {{ window.__tcAutoScrollCleanup(); }} catch (_) {{}}
                    window.__tcAutoScrollCleanup = null;
                }}
                function findScroller(startEl) {{
                    var el = startEl ? startEl.parentElement : null;
                    while (el && el !== document.body && el !== document.documentElement) {{
                        var style = window.getComputedStyle(el);
                        var ov = (style.overflowY || '').toLowerCase();
                        if ((ov === 'auto' || ov === 'scroll') && el.scrollHeight > el.clientHeight + 8) {{
                            return el;
                        }}
                        el = el.parentElement;
                    }}
                    return document.querySelector('[data-testid="stMain"]')
                        || document.querySelector('section.main')
                        || document.scrollingElement
                        || document.documentElement;
                }}
                function scrollBottom(smooth) {{
                    var anchor = document.getElementById('tc-chat-bottom-anchor');
                    var scroller = findScroller(anchor);
                    if (anchor && typeof anchor.scrollIntoView === 'function') {{
                        anchor.scrollIntoView({{ behavior: smooth ? 'smooth' : 'auto', block: 'end' }});
                    }} else if (scroller) {{
                        scroller.scrollTo({{ top: scroller.scrollHeight, behavior: smooth ? 'smooth' : 'auto' }});
                    }}
                }}
                requestAnimationFrame(function() {{ scrollBottom(true); }});
                setTimeout(function() {{ scrollBottom(true); }}, 120);

                if ({watch_js}) {{
                    var userPaused = false;
                    var onWheel = function(ev) {{ if (ev.deltaY < -4) userPaused = true; }};
                    var onKey = function(ev) {{
                        if (ev.key === 'PageUp' || ev.key === 'ArrowUp' || ev.key === 'Home') userPaused = true;
                    }};
                    var touchStartY = null;
                    var onTouchStart = function(ev) {{
                        if (ev.touches && ev.touches.length) touchStartY = ev.touches[0].clientY;
                    }};
                    var onTouchMove = function(ev) {{
                        if (touchStartY !== null && ev.touches && ev.touches.length) {{
                            if (ev.touches[0].clientY - touchStartY > 18) userPaused = true;
                        }}
                    }};
                    window.addEventListener('wheel', onWheel, {{ passive: true }});
                    window.addEventListener('keydown', onKey, {{ passive: true }});
                    window.addEventListener('touchstart', onTouchStart, {{ passive: true }});
                    window.addEventListener('touchmove', onTouchMove, {{ passive: true }});

                    var anchor = document.getElementById('tc-chat-bottom-anchor');
                    var watchRoot = (anchor && anchor.parentElement)
                        || document.querySelector('[data-testid="stMainBlockContainer"]')
                        || document.body;
                    var rafPending = false;
                    var obs = new MutationObserver(function() {{
                        if (userPaused || rafPending) return;
                        rafPending = true;
                        requestAnimationFrame(function() {{
                            rafPending = false;
                            if (!userPaused) scrollBottom(false);
                        }});
                    }});
                    obs.observe(watchRoot, {{ childList: true, subtree: true, characterData: true }});

                    var cleanup = function() {{
                        obs.disconnect();
                        window.removeEventListener('wheel', onWheel);
                        window.removeEventListener('keydown', onKey);
                        window.removeEventListener('touchstart', onTouchStart);
                        window.removeEventListener('touchmove', onTouchMove);
                    }};
                    window.__tcAutoScrollCleanup = cleanup;
                    setTimeout(cleanup, 25000);
                }}
            }} catch (e) {{}}
        }})();
        </script>
    """
    try:
        st.html(html_payload, unsafe_allow_javascript=True)
    except TypeError:
        components.html(html_payload.replace("document.", "window.parent.document."), height=0)

_DEFAULT_FINANCE_STARTERS = [
    (
        "Credit Bureau Intelligence",
        "MFI Score & Underwriting Thresholds",
        "Explain MFI Score and how lenders use it in microfinance underwriting.",
    ),
    (
        "Lending Comparison",
        "SHG vs JLG in MFI Lending",
        "Compare SHG vs JLG in MFI lending.",
    ),
    (
        "Credit Risk Metrics",
        "FOIR, LTV & DPD in Underwriting",
        "Explain FOIR, LTV, and DPD in loan underwriting.",
    ),
]


def _build_dynamic_starters(
    role_docs: list[dict[str, Any]],
) -> list[tuple[str, str, str]]:
    """Build 3 starter chips from actually uploaded docs, or general financial starters when KB is empty."""
    if not role_docs:
        return list(_DEFAULT_FINANCE_STARTERS)

    chips: list[tuple[str, str, str]] = []
    for d in role_docs[:2]:
        title = str(d.get("title") or "Document").strip()
        ver = str(d.get("version") or "").strip()
        dtype = str(d.get("doc_type") or "Uploaded Doc").strip()
        label = f"{title} ({ver})" if ver else title
        chips.append(
            (
                dtype,
                f"Summarize {label[:42]}",
                f"Summarize the key rules, scope, and highlights from {label}.",
            )
        )
    if len(chips) < 3:
        chips.append(_DEFAULT_FINANCE_STARTERS[0])
    if len(chips) < 3:
        chips.append(_DEFAULT_FINANCE_STARTERS[1])
    return chips[:3]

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
                "documents!inner(title, version, status, owner_name, product_line, storage_path, file_ext)"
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
                    "storage_path": doc.get("storage_path"),
                    "file_ext": doc.get("file_ext"),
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


def _expand_version_comparison_chunks(
    query: str,
    initial_chunks: list[dict[str, Any]],
    active_role: str,
) -> list[dict[str, Any]]:
    """Ensure every permitted old & new document in the matched product domain is represented on comparison queries."""
    domains = ai_client.detect_query_domains(query)
    if not domains:
        return initial_chunks
    try:
        role_docs = fetch_documents(role_filter=active_role)
    except Exception:
        return initial_chunks

    existing_doc_keys = {
        (
            str(c.get("doc_title") or "").strip().lower(),
            str(c.get("doc_version") or "").strip().lower(),
        )
        for c in initial_chunks
    }
    expanded = list(initial_chunks)
    seen_title_ver: set[tuple[str, str]] = set(existing_doc_keys)

    for doc in role_docs:
        doc_id = str(doc.get("id") or "")
        title = str(doc.get("title") or "").strip()
        version = str(doc.get("version") or "").strip()
        if not doc_id or not title:
            continue
        tv_key = (title.lower(), version.lower())
        if tv_key in seen_title_ver:
            continue

        # Check if this document belongs to any requested product domain
        probe_chunk = {
            "doc_title": title,
            "product_line": doc.get("product_line") or "",
            "content": f"{title} {doc.get('product_line') or ''}",
        }
        if not any(ai_client._chunk_matches_domain(probe_chunk, d) for d in domains):
            continue

        try:
            doc_chunks = fetch_document_chunks(doc_id)
        except Exception:
            continue

        permitted_chunks = [
            ch for ch in doc_chunks
            if active_role == "Admin" or active_role in (ch.get("allowed_roles") or [])
        ]
        if not permitted_chunks:
            continue

        seen_title_ver.add(tv_key)
        # Prefer Slide/Page 1 overview chunk (or lowest page) so the model sees status, version, and summary
        best_ch = permitted_chunks[0]
        expanded.append(
            {
                "chunk_id": best_ch.get("id"),
                "document_id": doc_id,
                "storage_path": doc.get("storage_path"),
                "file_ext": doc.get("file_ext"),
                "doc_title": title,
                "doc_version": version,
                "doc_status": doc.get("status", "Approved"),
                "owner_name": doc.get("owner_name", ""),
                "product_line": doc.get("product_line", ""),
                "page_or_slide": best_ch.get("page_or_slide", 1),
                "section_tag": best_ch.get("section_tag", "GENERAL"),
                "content": best_ch.get("content", ""),
                "similarity": 0.62,
                "rrf_score": 0.0155,
                "_expanded_doc": True,
            }
        )
    return expanded


def _kb_status_meta(cits: list[dict[str, Any]]) -> tuple[str, str]:
    """Return (pill_css_class, accurate_approval_label) matching the exact statuses in `cits`."""
    statuses = {str(c.get("doc_status") or "Approved") for c in cits}
    if cits and statuses == {"Approved"}:
        return "tc-pill-green", "Owner Approved · Internal CIBIL KB"
    if "Outdated" in statuses and "Under Review" in statuses:
        return "tc-pill-amber", "Includes Outdated & Under Review Docs · Internal CIBIL KB"
    if "Outdated" in statuses:
        return "tc-pill-amber", "Includes Outdated / Superseded Docs · Internal CIBIL KB"
    return "tc-pill-amber", "Includes Docs Under Review · Internal CIBIL KB"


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
    # Enrich storage_path/file_ext and provider_used so citations persist cleanly across reloads
    enriched_cits = [
        dict(c, provider_used=provider_used)
        for c in ai_client.enrich_citations_with_doc_meta(citations)
    ]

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


@st.cache_data(ttl=120, show_spinner=False)
def _cached_role_safe_bytes(
    storage_path: str,
    file_ext: str,
    active_role: str,
) -> tuple[bytes, list[Any], str]:
    """Build and cache a RoleShield-filtered document in memory (zero disk writes)."""
    raw_io = download_bytes(storage_path)
    safe_io, hidden, mime = build_role_safe_file(raw_io, file_ext, active_role)
    return safe_io.getvalue(), hidden, mime


@st.dialog("RoleShield Document Preview", width="large")
def _open_doc_preview_dialog(cit: dict[str, Any], active_role: str, user_email: str) -> None:
    """In-chat modal displaying a RoleShield-filtered slide/page preview with cited ref highlighted."""
    enriched = ai_client.enrich_citations_with_doc_meta([cit])[0]
    storage_path = str(enriched.get("storage_path") or "")
    file_ext = str(enriched.get("file_ext") or "").lower().lstrip(".")
    doc_title = str(enriched.get("doc_title") or "CIBIL Document")
    doc_version = str(enriched.get("doc_version") or "")
    doc_status = str(enriched.get("doc_status") or "Approved")
    cited_ref = int(enriched.get("page_or_slide") or 1)

    if not storage_path:
        st.warning("Source binary metadata is unavailable for this citation.")
        st.write(enriched.get("content") or "")
        return

    status_cls = "tc-pill-green" if doc_status == "Approved" else "tc-pill-amber"
    top_l, top_r = st.columns([3.2, 1.5], vertical_alignment="center")
    with top_l:
        st.markdown(
            f"<div style='font-weight:800; font-size:1.1rem; color:#063B5C;'>{html.escape(doc_title)} "
            f"<span style='font-weight:500; color:#64748B;'>{html.escape(doc_version)}</span></div>"
            f"<div style='margin-top:4px;'>"
            f"<span class='tc-pill {status_cls}'>{html.escape(doc_status)}</span>"
            f"<span class='tc-pill tc-pill-teal'>RoleShield: {html.escape(active_role)}</span>"
            f"<span class='tc-pill tc-pill-navy'>Cited Ref: Slide/Page {cited_ref}</span>"
            f"</div>",
            unsafe_allow_html=True,
        )
    with top_r:
        try:
            safe_bytes, hidden_dl, mime = _cached_role_safe_bytes(storage_path, file_ext, active_role)
            dl_name = safe_download_filename(doc_title, active_role, file_ext)
            if st.download_button(
                "Download Role-Safe Copy",
                data=safe_bytes,
                file_name=dl_name,
                mime=mime,
                type="primary",
                icon=":material/download:",
                key=f"dlg_dl_{enriched.get('document_id')}_{cited_ref}_{active_role}",
                width="stretch",
            ):
                insert_audit_log(
                    user_email=user_email,
                    user_role=active_role,
                    action_type="DOC_DOWNLOADED",
                    masked_input=doc_title[:160],
                    details=f"Downloaded {dl_name} from preview · stripped: {hidden_dl}",
                )
        except Exception as exc:
            st.caption(f"Download unavailable: {exc}")

    st.divider()
    raw_io = download_bytes(storage_path)

    if file_ext == "pptx":
        slides = inspect_pptx_slides(raw_io, active_role)
        total = len(slides)
        hidden_nums = [s["slide_num"] for s in slides if not s["allowed"]]
        permitted_cnt = total - len(hidden_nums)
        if hidden_nums:
            st.info(
                f"RoleShield Active for **{active_role}**: Showing **{permitted_cnt} of {total}** slides · "
                f"**{len(hidden_nums)}** restricted slide(s) masked (`Slides {', '.join(map(str, hidden_nums))}`)."
            )
        else:
            st.success(f"RoleShield Active for **{active_role}**: All **{total}** slides authorized.")

        def _render_pptx_slide_card(s: dict[str, Any], *, highlighted: bool = False) -> None:
            tag = s["section_tag"]
            if not s["allowed"]:
                st.markdown(
                    f"<div class='tc-slide-card tc-slide-hidden'>"
                    f"<div><strong>{svg_icon('lock', 14, '#991B1B')}Slide {s['slide_num']} — Hidden Live by RoleShield ([{html.escape(tag)}])</strong></div>"
                    f"<div style='font-size:0.84rem; margin-top:4px;'>Authorized only for: {html.escape(', '.join(s['allowed_roles']))}.</div>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
                return
            wrap_cls = "tc-dialog-cite-highlight" if highlighted else "tc-slide-card tc-slide-general"
            cite_badge = (
                "<span class='tc-pill tc-pill-navy'>Cited Slide</span>"
                if highlighted
                else ""
            )
            tag_pill = (
                f"<span class='tc-pill tc-pill-amber'>[{html.escape(tag)}]</span>"
                if tag != "GENERAL"
                else "<span class='tc-pill tc-pill-teal'>GENERAL</span>"
            )
            bullets = "\n".join(f"- {ln.lstrip('•-* ').strip()}" for ln in s.get("body_lines", []))
            st.markdown(
                f"<div class='{wrap_cls}'>"
                f"<div style='display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px; margin-bottom:6px;'>"
                f"<strong style='color:#063B5C;'>Slide {s['slide_num']}: {html.escape(s['title'])}</strong>"
                f"<div>{cite_badge}{tag_pill}</div>"
                f"</div></div>",
                unsafe_allow_html=True,
            )
            if bullets:
                st.markdown(bullets)
            for tbl in s.get("tables", []):
                if tbl and len(tbl) > 1:
                    import pandas as pd

                    df = pd.DataFrame(tbl[1:], columns=tbl[0])
                    st.dataframe(df, width="stretch", hide_index=True)

        cited_slide = next((s for s in slides if s["slide_num"] == cited_ref), None)
        if cited_slide:
            st.markdown(f"#### Highlighted Cited Slide (Slide {cited_ref})")
            _render_pptx_slide_card(cited_slide, highlighted=True)

        st.markdown("#### Full Deck Slide-by-Slide Preview (RoleShield Applied)")
        for s in slides:
            if cited_slide and s["slide_num"] == cited_ref:
                continue
            _render_pptx_slide_card(s, highlighted=False)
        return

    if file_ext == "pdf":
        pages = inspect_pdf_pages(raw_io, active_role)
        total = len(pages)
        hidden_pgs = [p["page_num"] for p in pages if not p["allowed"]]
        st.info(
            f"RoleShield Active for **{active_role}**: **{total - len(hidden_pgs)} of {total}** pages authorized"
            + (f" · Hidden Live: Pages {', '.join(map(str, hidden_pgs))}." if hidden_pgs else ".")
        )
        png_bytes, meta = render_pdf_page_png(raw_io, cited_ref, active_role)
        st.markdown(f"#### Highlighted Cited Page (Page {cited_ref})")
        if png_bytes:
            st.image(png_bytes, caption=f"Page {cited_ref} of {total}", width="stretch")
        else:
            st.markdown(
                f"<div class='tc-slide-card tc-slide-hidden'>"
                f"<strong>{svg_icon('lock', 14, '#991B1B')}Page {cited_ref} — Hidden Live by RoleShield ([{html.escape(meta['section_tag'])}])</strong>"
                f"</div>",
                unsafe_allow_html=True,
            )
        st.markdown("#### Page Directory")
        for p in pages:
            if p["allowed"]:
                with st.expander(f"Page {p['page_num']} · [{p['section_tag']}]", expanded=False):
                    st.write(p["text"][:1500])
            else:
                st.markdown(
                    f"<div class='tc-slide-card tc-slide-hidden'>"
                    f"<strong>{svg_icon('lock', 13, '#991B1B')}Page {p['page_num']} — Hidden Live by RoleShield ([{html.escape(p['section_tag'])}])</strong>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
        return

    if file_ext == "docx":
        blocks = inspect_docx_blocks(raw_io, active_role)
        for blk in blocks:
            if not blk["allowed"]:
                st.markdown(
                    f"<div class='tc-slide-card tc-slide-hidden'>"
                    f"<strong>{svg_icon('lock', 13, '#991B1B')}Section Hidden Live by RoleShield ([{html.escape(blk['section_tag'])}])</strong>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
            elif blk["kind"] == "table" and blk.get("rows"):
                import pandas as pd

                rows = blk["rows"]
                df = pd.DataFrame(rows[1:], columns=rows[0]) if len(rows) > 1 else pd.DataFrame(rows)
                st.dataframe(df, width="stretch", hide_index=True)
            elif blk["kind"] == "h1":
                st.markdown(f"### {blk['text']}")
            elif blk["kind"] == "h2":
                st.markdown(f"#### {blk['text']}")
            else:
                st.write(blk["text"])
        return

    if file_ext == "xlsx":
        import pandas as pd

        sheets = inspect_xlsx_sheets(raw_io)
        for s_name, rows in sheets.items():
            st.markdown(f"**Sheet: {s_name}**")
            if rows and len(rows) > 1:
                st.dataframe(pd.DataFrame(rows[1:], columns=rows[0]), width="stretch", hide_index=True)
        return

    if file_ext in ("txt", "md", "csv"):
        blocks = inspect_text_blocks(raw_io, active_role)
        for blk in blocks:
            if not blk["allowed"]:
                st.markdown(
                    f"<div class='tc-slide-card tc-slide-hidden'>"
                    f"<strong>{svg_icon('lock', 13, '#991B1B')}Section {blk['section_num']} — Hidden Live by RoleShield ([{html.escape(blk['section_tag'])}])</strong>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(blk["text"])
        return

    st.write(enriched.get("content") or "")


_EXT_MIME_MAP = {
    "pdf": "application/pdf",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
}


def _render_doc_action_buttons(
    cit: dict[str, Any],
    *,
    view_key: str,
    dl_key: str,
    active_role: str,
    user_email: str,
) -> None:
    """Render paired `View Doc` modal trigger and deferred `Download Role-Safe Copy` button."""
    storage_path = str(cit.get("storage_path") or "")
    file_ext = str(cit.get("file_ext") or "").lower().lstrip(".")
    doc_title = str(cit.get("doc_title") or "Document")
    cited_ref = int(cit.get("page_or_slide") or 1)

    c_view, c_dl = st.columns(2, gap="small")
    with c_view:
        if st.button(
            "View Doc",
            key=view_key,
            icon=":material/preview:",
            width="stretch",
            disabled=not bool(cit.get("document_id")),
        ):
            insert_audit_log(
                user_email=user_email,
                user_role=active_role,
                action_type="DOC_VIEWED",
                masked_input=f"{doc_title} (Slide/Page {cited_ref})"[:180],
                details=f"Opened in-chat preview modal ({active_role})",
            )
            _open_doc_preview_dialog(cit, active_role, user_email)
    with c_dl:
        if storage_path and file_ext:
            dl_name = safe_download_filename(doc_title, active_role, file_ext)
            mime = _EXT_MIME_MAP.get(file_ext, "application/octet-stream")
            if st.download_button(
                "Download Role-Safe Copy",
                data=lambda sp=storage_path, ext=file_ext, r=active_role: _cached_role_safe_bytes(sp, ext, r)[0],
                file_name=dl_name,
                mime=mime,
                icon=":material/download:",
                key=dl_key,
                width="stretch",
            ):
                try:
                    _, hidden_items, _ = _cached_role_safe_bytes(storage_path, file_ext, active_role)
                except Exception:
                    hidden_items = []
                insert_audit_log(
                    user_email=user_email,
                    user_role=active_role,
                    action_type="DOC_DOWNLOADED",
                    masked_input=doc_title[:160],
                    details=f"Downloaded {dl_name} · stripped: {hidden_items}",
                )
        else:
            st.button(
                "Download Role-Safe Copy",
                key=f"{dl_key}_missing",
                disabled=True,
                width="stretch",
            )


def _render_inline_citations_strip(
    cits: list[dict[str, Any]],
    scope_key: str,
    active_role: str,
    user_email: str,
) -> None:
    """Render an inline Citations Strip with View Doc + Download Role-Safe Copy at card bottom."""
    enriched_cits = ai_client.enrich_citations_with_doc_meta(cits)
    if not enriched_cits:
        return
    st.markdown('<div class="tc-inline-cites-hdr">Cited Sources</div>', unsafe_allow_html=True)
    for i, cit in enumerate(enriched_cits):
        lbl_col, act_col = st.columns([1.35, 1.65], vertical_alignment="center")
        with lbl_col:
            title = html.escape(str(cit.get("doc_title") or "Source"))
            ver = html.escape(str(cit.get("doc_version") or ""))
            ref = cit.get("page_or_slide") or 1
            st.markdown(
                f"<div class='tc-inline-cite-label'><strong>[{cit['source_num']}]</strong> {title} "
                f"<span style='color:#64748B;'>{ver} · Slide/Page {ref}</span></div>",
                unsafe_allow_html=True,
            )
        with act_col:
            _render_doc_action_buttons(
                cit,
                view_key=f"inline_view_{scope_key}_{i}_{cit.get('document_id')}_{ref}",
                dl_key=f"inline_dl_{scope_key}_{i}_{cit.get('document_id')}_{ref}",
                active_role=active_role,
                user_email=user_email,
            )


def _render_saved_message(
    msg: dict[str, Any],
    idx: int,
    active_role: str = "Product",
    user_email: str = "",
) -> None:
    """Render a persisted user or assistant message cleanly using native st.markdown."""
    if msg.get("sender") == "user":
        st.markdown(
            f'<div class="tc-chat-user-wrap"><div class="tc-chat-user">{html.escape(msg.get("content", ""))}</div></div>',
            unsafe_allow_html=True,
        )
        return

    cits = ai_client.enrich_citations_with_doc_meta(msg.get("citations_json") or [])
    conf = msg.get("confidence") or "Medium"
    tok = int(msg.get("tokens_used") or 0)
    lat_s = (int(msg.get("latency_ms") or 0)) / 1000.0
    content = ai_client.normalize_markdown(msg.get("content") or "")
    msg_id = msg.get("id", f"local_{idx}")
    default_provider = "Groq" if conf == "General Financial" else "Synapse AI"
    provider_used = (
        msg.get("provider_used")
        or (cits[0].get("provider_used") if cits else None)
        or st.session_state.get("msg_provider_map", {}).get(msg_id)
        or default_provider
    )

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

    if conf == "Guide":
        badge_cls = "tc-pill-green"
        approval_label = "Synapse AI Guide"
        footer_parts = [approval_label]
    elif conf == "General Financial":
        badge_cls = "tc-pill-amber"
        approval_label = "General Financial Intelligence · Verify Against Internal CIBIL Policy"
        footer_parts = ["General Financial Intelligence", provider_used]
    else:
        badge_cls, approval_label = _kb_status_meta(cits)
        footer_parts = [approval_label, f"Confidence: {conf}", provider_used]

    if lat_s > 0:
        footer_parts.append(f"{lat_s:.1f}s")
    footer_text = " · ".join(footer_parts)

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
        st.markdown(content)

        if cits:
            _render_inline_citations_strip(cits, f"msg_{idx}", active_role, user_email)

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
        _render_saved_message(
            {"sender": "user", "content": raw_query.strip()},
            0,
            active_role=active_role,
            user_email=user_email,
        )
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
            active_role=active_role,
            user_email=user_email,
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
    st.markdown('<div id="tc-chat-bottom-anchor" style="height:1px;"></div>', unsafe_allow_html=True)
    scroll_slot = st.empty()
    with live_card_slot.container(border=True):
        live_header_slot = st.empty()
        live_header_slot.markdown(_header_markup(verifying_pill_html), unsafe_allow_html=True)
        live_notice_slot = st.empty()
        live_usage_slot = st.empty()
        status_slot = st.empty()
        status_slot.markdown(
            render_typing_indicator_html("1/3 GuardLLM PII check..."),
            unsafe_allow_html=True,
        )
        live_body_slot = st.empty()
        live_cites_slot = st.empty()
        live_footer_slot = st.empty()

        with scroll_slot:
            _scroll_chat_to_bottom(f"start_{int(t_start * 1000)}", watch_stream=True)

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
            if src_rail_slot is not None:
                src_rail_slot.empty()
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
            with scroll_slot:
                _scroll_chat_to_bottom(f"guard_{int(time.perf_counter() * 1000)}", watch_stream=False)
            return

        # Step 2: Conditional rewrite + RoleShield + Hybrid pgvector Retrieval
        status_slot.markdown(
            render_typing_indicator_html("2/3 Searching CIBIL docs with RoleShield..."),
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
            if src_rail_slot is not None:
                src_rail_slot.empty()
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
            with scroll_slot:
                _scroll_chat_to_bottom(f"guard_{int(time.perf_counter() * 1000)}", watch_stream=False)
            return

        is_cmp_query = ai_client.is_version_comparison_query(
            guard.masked_text
        ) or ai_client.is_version_comparison_query(search_query)
        chunks = match_documents_hybrid_rls(
            search_query,
            q_vec,
            match_count=18 if is_cmp_query else 10,
            active_role=active_role,
        )
        if slide_ref is not None:
            slide_chunks = _fetch_specific_slide_chunks(slide_ref, search_query)
            existing_ids = {str(c.get("chunk_id")) for c in chunks}
            for sc in slide_chunks:
                if str(sc.get("chunk_id")) not in existing_ids:
                    chunks.insert(0, sc)

        if is_cmp_query:
            chunks = _expand_version_comparison_chunks(search_query, chunks, active_role)

        route_tier, relevant_chunks = ai_client.route_query_tier(
            search_query, chunks, history=history, raw_query=guard.masked_text
        )

        if route_tier == 3:
            if src_rail_slot is not None:
                src_rail_slot.empty()
            total_ms = int((time.perf_counter() - t_start) * 1000)
            has_unverified_term = bool(ai_client._unrecognized_subject_tokens(guard.masked_text))
            refusal_msg = (
                ai_client.UNRECOGNIZED_TERM_MESSAGE
                if has_unverified_term
                else ai_client.OFF_TOPIC_REFUSAL_MESSAGE
            )
            insert_audit_log(
                user_email=user_email,
                user_role=active_role,
                action_type="KB_GATE_BLOCK",
                masked_input=guard.masked_text[:300],
                details="Tier 3 Out of Scope / Unverified Term · 0 answer tokens",
                latency_ms=total_ms,
            )
            _persist_turn(
                db_ready=db_ready,
                user_email=user_email,
                active_role=active_role,
                session_id=session_id,
                masked_user_text=guard.masked_text,
                assistant_text=refusal_msg,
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
                    <div style="font-size:0.93rem; line-height:1.6;">{html.escape(refusal_msg)}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            with scroll_slot:
                _scroll_chat_to_bottom(f"guard_{int(time.perf_counter() * 1000)}", watch_stream=False)
            return

        if not ai_client.is_configured():
            live_card_slot.error("Synapse AI service is not configured yet.")
            return

        # Step 3: Transition smoothly from pulsing dots to live streaming in the exact same container
        stream_meta: dict[str, Any] = {}
        is_tier2 = route_tier == 2
        if is_tier2:
            stream_pill = tier2_pill_html
        else:
            p_cls, p_lbl = _kb_status_meta(relevant_chunks)
            stream_pill = f'<span class="tc-pill {p_cls}" style="margin:0;">{html.escape(p_lbl)}</span>'
        stream_model_tier = "primary"
        stream_out_cap = 900 if is_cmp_query else (700 if is_tier2 else 650)

        live_header_slot.markdown(_header_markup(stream_pill), unsafe_allow_html=True)
        if is_tier2:
            live_notice_slot.markdown(tier2_notice_markup, unsafe_allow_html=True)
        status_slot.markdown(
            render_typing_indicator_html("3/3 Streaming Synapse AI..."),
            unsafe_allow_html=True,
        )
        live_usage_slot.markdown(
            _render_ai_usage_bar_html(
                streaming=True,
                model_hint=ai_client.get_model_id(stream_model_tier),
                out_cap=stream_out_cap,
            ),
            unsafe_allow_html=True,
        )

        try:
            status_slot.empty()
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
                    # Clear the refused Tier-1 text before re-streaming Tier-2 answer
                    # so the user never sees the stale "No approved document..." message.
                    live_body_slot.empty()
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
        clean_answer = ai_client.normalize_markdown(finalized["answer"]) or finalized["answer"]
        cits = ai_client.enrich_citations_with_doc_meta(finalized["citations"])
        new_asst_idx = len(history) + 1

        # Render normalized native Markdown (clean bold, bullets & GFM tables), Inline Citations Strip, AI Usage & Copy
        live_body_slot.markdown(clean_answer)
        live_usage_slot.empty()
        if cits:
            with live_cites_slot.container():
                _render_inline_citations_strip(
                    cits, f"msg_{new_asst_idx}", active_role, user_email
                )

        if is_tier2:
            footer_label = f"General Financial Intelligence · {provider_used} · {lat_s:.1f}s"
        else:
            p_cls, lbl = _kb_status_meta(cits)
            if not finalized.get("refused"):
                live_header_slot.markdown(
                    _header_markup(f'<span class="tc-pill {p_cls}" style="margin:0;">{html.escape(lbl)}</span>'),
                    unsafe_allow_html=True,
                )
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
                    st.code(clean_answer, language=None)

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
        assistant_text=clean_answer,
        citations=cits,
        confidence="Out of Scope" if finalized.get("refused") else finalized["confidence"],
        tokens_used=total_tokens,
        latency_ms=total_ms,
        provider_used=provider_used,
    )

    # Update Cited Sources rail smoothly in the same @st.fragment pass
    if src_rail_slot is not None:
        if cits:
            with src_rail_slot.container():
                _render_sources_rail(
                    cits,
                    key_prefix=f"turn_{new_asst_idx}",
                    active_role=active_role,
                    user_email=user_email,
                )
        else:
            src_rail_slot.empty()

    with scroll_slot:
        _scroll_chat_to_bottom(f"done_{int(time.perf_counter() * 1000)}", watch_stream=False)


def _render_sources_rail(
    citations: list[dict[str, Any]],
    key_prefix: str = "hist",
    active_role: str = "Product",
    user_email: str = "",
) -> None:
    """Render the sticky Cited Sources Inspector rail with View Doc & Role-Safe Download."""
    enriched_cits = ai_client.enrich_citations_with_doc_meta(citations)
    st.markdown('<div class="tc-sources-sticky">', unsafe_allow_html=True)
    st.markdown(f"#### Cited Sources ({len(enriched_cits)})")
    for i, cit in enumerate(enriched_cits):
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
            ref = cit.get("page_or_slide")
            _render_doc_action_buttons(
                cit,
                view_key=f"rail_view_{key_prefix}_{i}_{cit.get('document_id')}_{ref}",
                dl_key=f"rail_dl_{key_prefix}_{i}_{cit.get('document_id')}_{ref}",
                active_role=active_role,
                user_email=user_email,
            )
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
    last_asst_idx = -1
    for rev_i in range(len(messages) - 1, -1, -1):
        if messages[rev_i].get("sender") == "assistant":
            latest_citations = messages[rev_i].get("citations_json") or []
            last_asst_idx = rev_i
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

    # Empty Chat State: spacious centered Claude-style welcome (Sources rail activates on submit)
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

            role_docs = fetch_documents(role_filter=active_role) if db_ready else []
            starters = _build_dynamic_starters(role_docs)
            _, starter_area, _ = st.columns([0.08, 0.84, 0.08])
            with starter_area:
                if not role_docs:
                    st.caption(
                        "No uploaded documents in your role scope yet — upload PDF, PPTX, DOCX, XLSX, or TXT files in **Governance & Audit**, or start with general financial intelligence below."
                    )
                s_cols = st.columns(3, gap="medium")
                for idx, (category, title, prompt_text) in enumerate(starters):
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
            if latest_citations:
                show_sources = st.toggle(
                    f"Inspector ({len(latest_citations)})",
                    value=False,
                    key=f"show_sources_{active_role}",
                )
            else:
                show_sources = False

        # Active Chat Canvas: cited sources render inline inside each chat message by default
        if show_sources and latest_citations:
            chat_col, src_col = st.columns([0.65, 0.35], gap="large")
            src_rail_slot = src_col.empty()
            with src_rail_slot.container():
                _render_sources_rail(
                    latest_citations,
                    key_prefix=f"turn_{last_asst_idx}",
                    active_role=active_role,
                    user_email=user_email,
                )
        else:
            _, chat_col, _ = st.columns([0.08, 0.84, 0.08])

        with chat_col:
            for idx, msg in enumerate(messages):
                _render_saved_message(msg, idx, active_role=active_role, user_email=user_email)
            live_turn_slot = st.container()
            st.markdown('<div id="tc-chat-bottom-anchor" style="height:1px;"></div>', unsafe_allow_html=True)
            scroll_state_key = f"last_scroll_sig_{active_role}"
            scroll_sig = f"{selected_id}:{len(messages)}"
            if messages and not pending_prompt and st.session_state.get(scroll_state_key) != scroll_sig:
                st.session_state[scroll_state_key] = scroll_sig
                _scroll_chat_to_bottom(f"hist_{len(messages)}_{int(time.time() * 1000)}")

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
        if had_welcome_view:
            if welcome_slot is not None:
                welcome_slot.empty()
            if st.session_state.get(f"show_sources_{active_role}", False):
                w_chat_col, w_src_col = live_turn_slot.columns([0.65, 0.35], gap="large")
                w_src_slot = w_src_col.empty()
            else:
                _, w_chat_col, _ = live_turn_slot.columns([0.08, 0.84, 0.08])
                w_src_slot = None
            with w_chat_col:
                _stream_and_persist_turn(
                    raw_query=user_prompt.strip(),
                    active_role=active_role,
                    user_email=user_email,
                    guard_mode=guard_mode,
                    db_ready=db_ready,
                    session_id=selected_id,
                    history=messages,
                    guard_banner_slot=guard_banner_slot,
                    src_rail_slot=w_src_slot,
                    welcome_slot=None,
                )
        else:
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
