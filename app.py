"""TruCortex + Bloomfire — Enterprise Knowledge Portal for TransUnion CIBIL."""

from __future__ import annotations

import html
from pathlib import Path

import streamlit as st

from services import ai_client, supabase_client
from ui.icons import svg_status_dot
from ui.styles import get_logo_data_uri, inject_styles
from ui.tab_governance import render_governance_tab
from ui.tab_radar import render_radar_tab
from ui.tab_roleshield import render_roleshield_tab
from ui.tab_schemalens import render_schemalens_tab
from ui.tab_search import render_search_tab

FAVICON_PATH = Path(__file__).resolve().parent / "assets" / "tu_favicon.png"

st.set_page_config(
    layout="wide",
    page_title="TruCortex + Bloomfire | TransUnion CIBIL",
    page_icon=str(FAVICON_PATH) if FAVICON_PATH.exists() else None,
    initial_sidebar_state="expanded",
)

inject_styles()

NAV_ITEMS = [
    ("search", "Synapse AI Search", ":material/manage_search:"),
    ("radar", "Impact & Conflict Radar", ":material/radar:"),
    ("roleshield", "RoleShield Vault", ":material/shield_lock:"),
    ("schemalens", "SchemaLens", ":material/schema:"),
    ("governance", "Governance & Audit", ":material/fact_check:"),
]


def _init_session_state() -> None:
    if "active_role" not in st.session_state:
        st.session_state["active_role"] = "Product"
    if "user_email" not in st.session_state:
        st.session_state["user_email"] = supabase_client.DEMO_ACCOUNTS["Product"]["email"]
    if "user_full_name" not in st.session_state:
        st.session_state["user_full_name"] = supabase_client.DEMO_ACCOUNTS["Product"]["full_name"]
    if "auth_mode" not in st.session_state:
        st.session_state["auth_mode"] = "Uninitialized"
    if "active_nav" not in st.session_state:
        st.session_state["active_nav"] = "search"


def _apply_demo_role(role_tier: str) -> None:
    res = supabase_client.switch_demo_role(role_tier)
    profile = res["profile"]
    st.session_state["sb_access_token"] = res.get("access_token")
    st.session_state["active_role"] = profile.get("role_tier", role_tier)
    st.session_state["user_email"] = profile.get("email", "")
    st.session_state["user_full_name"] = profile.get("full_name", role_tier)
    st.session_state["auth_mode"] = (
        "Demo Preview" if res.get("preview_only") else "Live Role Security"
    )


def _get_pending_alert_count() -> int:
    if not supabase_client.is_configured():
        return 0
    try:
        alerts = supabase_client.fetch_impact_alerts(status="pending")
        return len(alerts)
    except Exception:
        return 0


def _render_sidebar(logo_uri: str, pending_alerts: int) -> str:
    with st.sidebar:
        if logo_uri:
            st.markdown(
                f'<div style="padding: 4px 2px 10px 2px; border-bottom: 1px solid #E2E8F0; margin-bottom: 10px;">'
                f'<img src="{logo_uri}" alt="TransUnion CIBIL" style="height: 38px; width: auto;" />'
                f"</div>",
                unsafe_allow_html=True,
            )

        sb_ok = supabase_client.is_configured()
        groq_ok = ai_client.is_groq_configured()

        if sb_ok and st.session_state["auth_mode"] == "Uninitialized":
            _apply_demo_role(st.session_state["active_role"])

        st.markdown('<div class="tc-sidebar-section-label">Knowledge Workspace</div>', unsafe_allow_html=True)

        current_nav = st.session_state["active_nav"]
        for nav_key, nav_label, nav_icon in NAV_ITEMS:
            label = nav_label
            if nav_key == "radar" and pending_alerts > 0:
                label = f"{nav_label}  ({pending_alerts})"
            btn_type = "primary" if current_nav == nav_key else "secondary"
            if st.button(label, key=f"nav_{nav_key}", icon=nav_icon, type=btn_type, width="stretch"):
                st.session_state["active_nav"] = nav_key
                st.rerun()

        st.markdown('<div class="tc-sidebar-section-label">Demo Controls & Security</div>', unsafe_allow_html=True)
        with st.container(border=True):
            demo_roles = list(supabase_client.DEMO_ACCOUNTS.keys())
            current_idx = (
                demo_roles.index(st.session_state["active_role"])
                if st.session_state["active_role"] in demo_roles
                else 0
            )
            chosen_role = st.selectbox(
                "ManCom Demo Role Switcher",
                demo_roles,
                index=current_idx,
                help="Switches the active CIBIL persona and enforces live role-based access.",
            )
            if sb_ok and chosen_role != st.session_state["active_role"]:
                _apply_demo_role(chosen_role)
                st.rerun()
            elif not sb_ok:
                st.session_state["active_role"] = chosen_role

            guard_mode = st.radio(
                "GuardLLM PII Mode",
                ["Mask", "Block"],
                index=0,
                horizontal=True,
                help="Mask replaces PAN/Aadhaar/Phone/Email before AI; Block halts the request immediately.",
            )

        with st.expander("Platform Status & Sign-In", expanded=False):
            sb_status = "Connected" if sb_ok else "Not configured"
            groq_status = "Configured" if groq_ok else "Not configured"
            st.markdown(
                f"""
                <div style="font-size:0.84rem; line-height:1.7; margin-bottom:8px;">
                    <div>{svg_status_dot(sb_ok)}<strong>Access Governance:</strong> {sb_status}</div>
                    <div>{svg_status_dot(groq_ok, amber_when_off=True)}<strong>Synapse AI (Groq):</strong> {groq_status}</div>
                    <div style="color:#475569; margin-top:4px;">Security Mode: <code>{html.escape(st.session_state['auth_mode'])}</code></div>
                    <div style="color:#475569;">User: <code>{html.escape(st.session_state['user_email'])}</code></div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            with st.form("custom_login_form"):
                login_email = st.text_input("Custom Email")
                login_pw = st.text_input("Password", type="password")
                do_login = st.form_submit_button("Sign In", width="stretch")
            if do_login and sb_ok:
                try:
                    res = supabase_client.sign_in_email_password(login_email, login_pw)
                    prof = res["profile"]
                    st.session_state["sb_access_token"] = res["access_token"]
                    st.session_state["active_role"] = prof.get("role_tier", "Sales")
                    st.session_state["user_email"] = prof.get("email", login_email)
                    st.session_state["user_full_name"] = prof.get("full_name", login_email)
                    st.session_state["auth_mode"] = "Live Role Security"
                    st.success(f"Signed in as {st.session_state['active_role']}")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Sign-in failed: {exc}")

        return guard_mode


def main() -> None:
    _init_session_state()
    logo_uri = get_logo_data_uri()
    pending_alerts = _get_pending_alert_count()
    guard_mode = _render_sidebar(logo_uri, pending_alerts)

    active_role = st.session_state["active_role"]
    user_email = st.session_state["user_email"]
    user_name = st.session_state["user_full_name"]  # noqa: F841

    logo_html = (
        f'<img src="{logo_uri}" alt="TransUnion CIBIL" style="height: 36px; width: auto;" />'
        if logo_uri
        else '<strong style="color:#063B5C;">TransUnion CIBIL</strong>'
    )

    # ── Top Header Bar (perfectly vertically centered flex row) ────────────────
    st.markdown(
        f"""
        <div class="tc-topbar">
            <div class="tc-topbar-left">
                {logo_html}
                <div class="tc-topbar-divider"></div>
                <div class="tc-topbar-title-row">
                    <span class="tc-topbar-workspace">TruCortex</span>
                    <span class="tc-topbar-powered">Powered by Bloomfire Synapse AI</span>
                </div>
            </div>
            <div class="tc-topbar-right">
                <span class="tc-status-pill"><strong>Role:</strong>&nbsp;{html.escape(active_role)}</span>
                <span class="tc-status-pill tc-status-pill-green">
                    <span class="tc-dot-green"></span>GuardLLM: Active ({html.escape(guard_mode)})
                </span>
                <span class="tc-status-pill">Zero PII Stored</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── KB Document Search bar — full-width below header ──────────────────────
    doc_search_q = st.text_input(
        "Search Knowledge Base Documents",
        key="kb_doc_search",
        placeholder="🔍  Search uploaded documents in knowledge base (title, type, product line, owner)...",
        label_visibility="collapsed",
    )

    if not supabase_client.is_configured():
        st.warning(
            "Supabase is not configured yet. Follow the setup steps below to activate TruCortex + Bloomfire."
        )
        st.markdown(
            """
            1. Create a free Supabase project and run [`sql/schema.sql`](sql/schema.sql) in **Supabase → SQL Editor**.
            2. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill in `GROQ_API_KEY`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY`.
            3. Open **Governance & Audit** to upload your own PDF, PPTX, DOCX, XLSX, or TXT knowledge documents.
            """
        )
        return

    # Instant RLS-filtered Document Search Results drawer when top search bar has input
    if doc_search_q and doc_search_q.strip():
        q_norm = doc_search_q.strip().lower()
        all_role_docs = supabase_client.fetch_documents(role_filter=active_role)
        matched_docs = [
            d for d in all_role_docs
            if any(
                q_norm in str(d.get(field, "")).lower()
                for field in ("title", "doc_type", "product_line", "version", "owner_name", "status")
            )
        ]
        with st.container(border=True):
            hdr_c, clr_c = st.columns([5, 1], vertical_alignment="center")
            hdr_c.markdown(
                f"**Knowledge Base Documents matching `\"{html.escape(doc_search_q.strip())}\"`** "
                f"({len(matched_docs)} accessible for `{html.escape(active_role)}`)"
            )
            if clr_c.button("Clear", key="clear_kb_doc_search", icon=":material/close:", width="stretch"):
                st.session_state["kb_doc_search"] = ""
                st.rerun()

            if not matched_docs:
                st.info("No documents accessible for your role matched that search.")
            else:
                for d in matched_docs:
                    c1, c2, c3 = st.columns([3.4, 1.1, 1.1], vertical_alignment="center")
                    status_cls = "tc-pill-green" if d.get("status") == "Approved" else "tc-pill-amber"
                    c1.markdown(
                        f"**{html.escape(str(d['title']))}** ({html.escape(str(d['version']))}) &nbsp;"
                        f"<span class='tc-pill tc-pill-teal'>{html.escape(str(d['doc_type']))}</span>"
                        f"<span class='tc-pill {status_cls}'>{html.escape(str(d['status']))}</span><br/>"
                        f"<span style='font-size:0.8rem; color:#64748B;'>"
                        f"{html.escape(str(d['product_line']))} · Owner: {html.escape(str(d['owner_name']))}</span>",
                        unsafe_allow_html=True,
                    )
                    if c2.button(
                        "Open Vault",
                        key=f"kb_open_{d['id']}",
                        icon=":material/shield_lock:",
                        width="stretch",
                    ):
                        st.session_state["roleshield_selected_doc_id"] = d["id"]
                        st.session_state["active_nav"] = "roleshield"
                        st.rerun()
                    if c3.button(
                        "Ask AI",
                        key=f"kb_ask_{d['id']}",
                        icon=":material/auto_awesome:",
                        type="primary",
                        width="stretch",
                    ):
                        st.session_state["pending_starter_prompt"] = f"Summarize {d['title']} ({d['version']})"
                        st.session_state["active_nav"] = "search"
                        st.rerun()

    nav = st.session_state["active_nav"]
    if nav == "search":
        render_search_tab(active_role, user_email, guard_mode)
    elif nav == "radar":
        render_radar_tab(active_role, user_email)
    elif nav == "roleshield":
        render_roleshield_tab(active_role, user_email)
    elif nav == "schemalens":
        render_schemalens_tab(active_role, user_email, guard_mode)
    elif nav == "governance":
        render_governance_tab(active_role, user_email)


if __name__ == "__main__":
    main()
