"""View 2: Cross-Functional Impact & Conflict Radar with Human Gate persistence."""

from __future__ import annotations

import html

import streamlit as st

from services import ai_client, impact_radar
from services.supabase_client import fetch_impact_alerts


def _severity_pill(severity: str) -> str:
    if severity == "Rule Clash":
        return '<span class="tc-pill tc-pill-red">Rule Clash</span>'
    if severity == "Outdated Slide":
        return '<span class="tc-pill tc-pill-amber">Outdated Slide</span>'
    return '<span class="tc-pill tc-pill-amber">Review Needed</span>'


def _status_pill(status: str) -> str:
    if status == "confirmed":
        return '<span class="tc-pill tc-pill-green">Confirmed & Assigned</span>'
    if status == "dismissed":
        return '<span class="tc-pill tc-pill-navy">Dismissed</span>'
    return '<span class="tc-pill tc-pill-amber">Pending Human Gate</span>'


def render_radar_tab(active_role: str, user_email: str) -> None:
    """Render View 2: Cross-Functional Impact & Conflict Radar."""
    alerts = fetch_impact_alerts()
    pending_count = sum(1 for a in alerts if a.get("status") == "pending")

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

    ctrl1, ctrl2 = st.columns([2, 3], gap="medium")
    with ctrl1:
        if st.button(
            "Simulate CIR v5.0 Update Scan",
            icon=":material/sync:",
            type="primary",
            width="stretch",
        ):
            if not ai_client.is_configured():
                st.error("Synapse AI service is required to run live conflict detection.")
            else:
                with st.spinner("Scanning linked Operations, Technical, and Sales documents for rule conflicts..."):
                    created = impact_radar.simulate_cir_v5_scan(user_email, active_role)
                if created:
                    st.success(f"Detected and flagged {len(created)} new cross-functional conflict(s)!")
                    st.rerun()
                else:
                    st.info("Scan complete — all detected conflicts for CIR v5.0 are already tracked below.")

    with ctrl2:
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
                    <div>
                        <span class="tc-pill tc-pill-navy">Team: {html.escape(team)}</span>
                        {_severity_pill(alert.get("severity", "Review Needed"))}
                        {_status_pill(alert.get("status", "pending"))}
                    </div>
                    <div style="font-size: 0.82rem; color: #475569;">
                        Owner: <strong>{html.escape(str(owner_label))}</strong>
                    </div>
                </div>
                <h4 style="margin: 10px 0 4px 0; color: #063B5C;">
                    {html.escape(aff_label)}
                    <span style="font-weight: 400; color: #64748B; font-size: 0.9rem;">
                        ← impacted by {html.escape(trig_label)}
                    </span>
                </h4>
                <p style="margin: 4px 0 8px 0; color: #1E3A4C;">
                    {html.escape(alert.get("ai_summary", ""))}
                </p>
                <div class="tc-diff-box">
                    <div style="margin-bottom: 6px;">
                        <strong style="color: #B42318;">Existing Document Clause:</strong>
                        <span>"{html.escape(alert.get("old_excerpt", ""))}"</span>
                    </div>
                    <div>
                        <strong style="color: #0E6F3C;">New Spec Clause:</strong>
                        <span>"{html.escape(alert.get("new_excerpt", ""))}"</span>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if alert.get("status") == "pending":
            b1, b2, _spacer = st.columns([1.2, 1.0, 3.8])
            if b1.button(
                "Confirm",
                key=f"confirm_{alert['id']}",
                icon=":material/check_circle:",
                type="primary",
                width="stretch",
            ):
                impact_radar.review_alert(alert["id"], "confirmed", user_email, active_role)
                st.success(f"Assigned update task to {team} ({owner_label}).")
                st.rerun()
            if b2.button(
                "Dismiss",
                key=f"dismiss_{alert['id']}",
                icon=":material/close:",
                width="stretch",
            ):
                impact_radar.review_alert(alert["id"], "dismissed", user_email, active_role)
                st.info("Alert dismissed and logged.")
                st.rerun()
        elif alert.get("reviewed_by"):
            st.caption(f"Human Gate reviewed by `{alert['reviewed_by']}`")
