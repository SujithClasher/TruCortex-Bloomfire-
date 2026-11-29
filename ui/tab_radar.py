"""View 2: Cross-Functional Impact & Conflict Radar with Human Gate persistence."""

from __future__ import annotations

import html

import streamlit as st

from services import ai_client, impact_radar
from services.supabase_client import fetch_impact_alerts
from ui.styles import render_shimmer_skeleton_html, rerun_fragment


def _severity_pill(severity: str) -> str:
    if severity == "Rule Clash":
        return '<span class="tc-pill tc-pill-red">Rule Clash</span>'
    if severity == "Outdated Slide":
        return '<span class="tc-pill tc-pill-amber">Outdated Slide</span>'
    return '<span class="tc-pill tc-pill-amber">Review Needed</span>'


def _status_pill(status: str) -> str:
    if status == "confirmed":
        return '<span class="tc-pill tc-pill-green">Confirmed &amp; Assigned</span>'
    if status == "dismissed":
        return '<span class="tc-pill tc-pill-navy">Dismissed</span>'
    return '<span class="tc-pill tc-pill-amber">Pending Human Gate</span>'


@st.fragment
def _render_radar_fragment(active_role: str, user_email: str) -> None:
    """Isolated Impact Radar fragment — Confirm/Dismiss/Scan updates only this panel."""
    alerts = fetch_impact_alerts()
    pending_count = sum(1 for a in alerts if a.get("status") == "pending")
    confirmed_count = sum(1 for a in alerts if a.get("status") == "confirmed")
    dismissed_count = sum(1 for a in alerts if a.get("status") == "dismissed")

    # ── Dark-Navy Trigger Banner ──────────────────────────────────────────────
    st.markdown(
        f"""
        <div class="tc-radar-banner">
            <div>
                <div style="font-size: 0.75rem; letter-spacing: 0.08em; color: #7DD3FC; font-weight: 700;">
                    CHANGE DETECTED IN BLOOMFIRE
                </div>
                <div style="font-size: 1.32rem; font-weight: 700; margin-top: 2px;">
                    CIR v5.0 Specification Updated — Cross-Functional Impact Radar
                </div>
            </div>
            <div>
                <span style="background: #F59E0B; color: #1E293B; padding: 6px 15px; border-radius: 999px; font-weight: 800; font-size: 0.88rem;">
                    {pending_count} Flagged
                </span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── 3-Column KPI Strip + Right-Aligned Simulate Button ────────────────────
    k1, k2, k3, k4 = st.columns([1, 1, 1, 1.8], gap="medium", vertical_alignment="center")
    with k1:
        with st.container(border=True):
            st.metric("Pending Alerts", pending_count)
    with k2:
        with st.container(border=True):
            st.metric("Confirmed", confirmed_count)
    with k3:
        with st.container(border=True):
            st.metric("Dismissed", dismissed_count)
    with k4:
        scan_clicked = st.button(
            "Simulate CIR v5.0 Update",
            icon=":material/sync:",
            type="primary",
            width="stretch",
        )

    scan_slot = st.empty()
    if scan_clicked:
        if not ai_client.is_configured():
            scan_slot.error("Synapse AI service is required to run live conflict detection.")
        else:
            scan_slot.markdown(
                render_shimmer_skeleton_html(
                    "Scanning Operations, Technical, and Sales documents for CIR v5.0 rule conflicts..."
                ),
                unsafe_allow_html=True,
            )
            created = impact_radar.simulate_cir_v5_scan(user_email, active_role)
            scan_slot.empty()
            if created:
                st.success(f"Detected and flagged {len(created)} new cross-functional conflict(s)!")
                rerun_fragment()
            else:
                st.info("Scan complete — all detected conflicts for CIR v5.0 are already tracked below.")

    # ── Filter Row ────────────────────────────────────────────────────────────
    status_filter = st.radio(
        "Filter alerts",
        ["Pending", "Confirmed", "Dismissed", "All"],
        horizontal=True,
        label_visibility="collapsed",
    )

    filtered = alerts
    if status_filter != "All":
        target = status_filter.lower()
        filtered = [a for a in alerts if a.get("status") == target]

    if not filtered:
        st.info(f"No {status_filter.lower()} Impact Radar alerts found.")
        return

    # ── Alert Cards with Equal-Height 2-Column Old vs New Clause Comparison ───
    for alert in filtered:
        trig = alert.get("trigger_doc") or {}
        aff = alert.get("affected_doc") or {}
        trig_label = f"{trig.get('title', 'Updated Spec')} ({trig.get('version', '')})"
        aff_label = f"{aff.get('title', 'Linked Doc')} ({aff.get('version', '')})"
        owner_label = aff.get("owner_name", "Document Owner")
        team = alert.get("affected_team", "Operations")

        st.markdown(
            f"""
            <div class="tc-card">
                <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                    <div style="font-size: 1rem; font-weight: 700; color: #063B5C;">
                        <span class="tc-pill tc-pill-navy">{html.escape(team)}</span>
                        {html.escape(aff_label)}
                    </div>
                    <div style="display:flex; align-items:center; gap:4px; flex-wrap:wrap;">
                        {_severity_pill(alert.get("severity", "Review Needed"))}
                        {_status_pill(alert.get("status", "pending"))}
                    </div>
                </div>
                <div style="font-size: 0.82rem; color: #64748B; margin-top: 4px;">
                    Impacted by <strong>{html.escape(trig_label)}</strong> · Owner: <strong>{html.escape(str(owner_label))}</strong>
                </div>
                <p style="margin: 8px 0 4px 0; color: #1E3A4C; font-size: 0.92rem;">
                    {html.escape(alert.get("ai_summary", ""))}
                </p>
                <div class="tc-radar-diff-grid">
                    <div class="tc-diff-box">
                        <strong style="color: #B42318; font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em;">
                            Old Clause (Existing Document)
                        </strong><br/>
                        <span style="display:inline-block; margin-top:4px;">"{html.escape(alert.get("old_excerpt", ""))}"</span>
                    </div>
                    <div class="tc-diff-box-new">
                        <strong style="color: #0E6F3C; font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em;">
                            New Clause ({html.escape(trig_label)})
                        </strong><br/>
                        <span style="display:inline-block; margin-top:4px;">"{html.escape(alert.get("new_excerpt", ""))}"</span>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if alert.get("status") == "pending":
            b1, b2, _spacer = st.columns([1.3, 1.0, 3.7])
            if b1.button(
                "Confirm & Assign",
                key=f"confirm_{alert['id']}",
                icon=":material/check_circle:",
                type="primary",
                width="stretch",
            ):
                impact_radar.review_alert(alert["id"], "confirmed", user_email, active_role)
                st.success(f"Assigned update task to {team} ({owner_label}).")
                rerun_fragment()
            if b2.button(
                "Dismiss",
                key=f"dismiss_{alert['id']}",
                icon=":material/close:",
                width="stretch",
            ):
                impact_radar.review_alert(alert["id"], "dismissed", user_email, active_role)
                st.info("Alert dismissed and logged.")
                rerun_fragment()
        elif alert.get("reviewed_by"):
            st.caption(f"Human Gate reviewed by `{alert['reviewed_by']}`")


def render_radar_tab(active_role: str, user_email: str) -> None:
    """Render View 2: Cross-Functional Impact & Conflict Radar."""
    _render_radar_fragment(active_role, user_email)
