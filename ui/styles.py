"""Bloomfire-inspired Enterprise Knowledge Portal CSS for TransUnion CIBIL."""

from __future__ import annotations

import base64
from pathlib import Path

import streamlit as st

LOGO_PNG_PATH = Path(__file__).resolve().parent.parent / "assets" / "transunion_cibil_logo.png"
LOGO_SVG_PATH = Path(__file__).resolve().parent.parent / "assets" / "transunion_cibil_logo.svg"
TU_ICON_PATH = Path(__file__).resolve().parent.parent / "assets" / "tu_favicon.png"


def get_logo_data_uri() -> str:
    """Return base64 data URI for the local TransUnion CIBIL logo (PNG preferred, SVG fallback)."""
    if LOGO_PNG_PATH.exists():
        b64 = base64.b64encode(LOGO_PNG_PATH.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    if LOGO_SVG_PATH.exists():
        b64 = base64.b64encode(LOGO_SVG_PATH.read_bytes()).decode("ascii")
        return f"data:image/svg+xml;base64,{b64}"
    return ""


def get_tu_icon_data_uri() -> str:
    """Return base64 data URI for the transparent TU circle avatar icon."""
    if TU_ICON_PATH.exists():
        b64 = base64.b64encode(TU_ICON_PATH.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    return ""


BLOOMFIRE_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

/* Typography & Soft SaaS Canvas */
html, body, .stApp {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background-color: #F5F8FB;
    color: #0F2537;
    font-size: 14px;
}
h1, .tc-page-title {
    font-size: 24px !important;
    font-weight: 800 !important;
    color: #063B5C;
    letter-spacing: -0.02em;
}
h3, h4, .tc-card-title {
    font-size: 16px !important;
    font-weight: 700 !important;
    color: #063B5C;
}

/* Custom Thin Scrollbars */
::-webkit-scrollbar {
    width: 6px;
    height: 6px;
}
::-webkit-scrollbar-track {
    background: transparent;
}
::-webkit-scrollbar-thumb {
    background: #CBD5E1;
    border-radius: 999px;
}
::-webkit-scrollbar-thumb:hover {
    background: #94A3B8;
}

/* Hide default Streamlit chrome, Running... widget, and stale fade flicker
   while keeping the top-left sidebar expand button (`>>`) visible when collapsed */
#MainMenu,
[data-testid="stMainMenu"] {visibility: hidden;}
footer {visibility: hidden;}
[data-testid="stDecoration"] {display: none;}
[data-testid="stDeployButton"] {display: none;}
[data-testid="stToolbarActions"] {display: none;}
[data-testid="stStatusWidget"] {visibility: hidden;}
[data-testid="stExpandSidebarButton"],
[data-testid="stSidebarCollapsedControl"],
[data-testid="collapsedControl"] {
    visibility: visible !important;
    display: flex !important;
    opacity: 1 !important;
    color: #063B5C !important;
}
[data-stale="true"] {
    opacity: 1 !important;
    transition: opacity 0.15s ease;
}
header[data-testid="stHeader"] {
    background: transparent;
    height: 2.5rem;
}

.block-container {
    padding-top: 1.2rem;
    padding-bottom: 2.5rem;
    max-width: 1320px;
}

/* Bloomfire Light-Slate Left Sidebar Rail */
[data-testid="stSidebar"] {
    background-color: #F8FAFC;
    border-right: 1px solid #E2E8F0;
}
[data-testid="stSidebar"] .block-container {
    padding-top: 1rem;
    padding-bottom: 1.5rem;
}

/* Sidebar Navigation Rail Buttons */
[data-testid="stSidebar"] div[data-testid="stVerticalBlock"] button[kind="secondary"] {
    background: transparent;
    border: 1px solid transparent;
    border-left: 3px solid transparent;
    color: #334155;
    font-weight: 500;
    justify-content: flex-start;
    text-align: left;
    min-height: 42px;
    padding: 0.55rem 0.85rem;
    border-radius: 10px;
    transition: all 0.15s ease;
}
[data-testid="stSidebar"] div[data-testid="stVerticalBlock"] button[kind="secondary"]:hover {
    background: #EFF6FA;
    color: #063B5C;
    border-color: #E2E8F0;
}
[data-testid="stSidebar"] div[data-testid="stVerticalBlock"] button[kind="primary"] {
    background: #EBF7F9;
    border: 1px solid #CBEAF0;
    border-left: 3px solid #00A6CA;
    color: #063B5C;
    font-weight: 700;
    justify-content: flex-start;
    text-align: left;
    min-height: 42px;
    padding: 0.55rem 0.85rem;
    border-radius: 10px;
    box-shadow: 0 1px 3px rgba(0, 166, 202, 0.08);
}

/* Sidebar Control Card */
.tc-sidebar-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 12px 14px;
    margin-top: 10px;
    margin-bottom: 10px;
    box-shadow: 0 1px 4px rgba(6, 59, 92, 0.03);
}
.tc-sidebar-section-label {
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #64748B;
    margin: 10px 0 6px 2px;
}

/* Bloomfire Sleek White Top Application Header Bar */
.tc-topbar {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 14px;
    padding: 12px 20px;
    margin-bottom: 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: nowrap;
    gap: 14px;
    box-shadow: 0 2px 8px rgba(6, 59, 92, 0.04);
}
.tc-topbar-left {
    display: flex;
    align-items: center;
    gap: 14px;
    flex-wrap: nowrap;
    min-width: 0;
}
.tc-topbar-divider {
    width: 1px;
    height: 28px;
    background: #E2E8F0;
    flex-shrink: 0;
}
.tc-topbar-title-row {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: nowrap;
    white-space: nowrap;
}
.tc-topbar-workspace {
    font-size: 1.15rem;
    font-weight: 800;
    color: #063B5C;
    line-height: 1.2;
}
.tc-topbar-powered {
    font-size: 12px;
    font-weight: 600;
    color: #007A8C;
    background: #EBF7F9;
    border: 1px solid #BAE6EF;
    padding: 3px 10px;
    border-radius: 999px;
}
.tc-topbar-right {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 8px;
    flex-wrap: nowrap;
    white-space: nowrap;
    flex-shrink: 0;
}
.tc-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    color: #0F2537;
    padding: 5px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
}
.tc-status-pill-green {
    background: #ECFDF3;
    border-color: #ABEFC6;
    color: #067647;
}
.tc-dot-green {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #16A34A;
    display: inline-block;
}

/* Elevated Bloomfire Cards */
.tc-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 14px;
    padding: 18px 22px;
    margin-bottom: 14px;
    box-shadow: 0 2px 8px rgba(6, 59, 92, 0.04);
}
.tc-card-muted {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 14px 16px;
    margin-bottom: 10px;
    box-shadow: 0 1px 4px rgba(6, 59, 92, 0.03);
}
.tc-source-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-left: 3px solid #00A6CA;
    border-radius: 12px;
    padding: 12px 14px;
    margin-bottom: 8px;
    box-shadow: 0 1px 4px rgba(6, 59, 92, 0.03);
}

/* Bloomfire Search Hero */
.tc-search-hero {
    text-align: center;
    padding: 10px 12px 6px 12px;
    margin-bottom: 8px;
}
.tc-search-hero-title {
    font-size: 1.85rem;
    font-weight: 800;
    color: #063B5C;
    letter-spacing: -0.025em;
    margin-bottom: 4px;
}
.tc-search-hero-sub {
    font-size: 0.92rem;
    color: #475569;
}

/* Rounded Search Input with Cyan Focus Glow */
div[data-testid="stTextInput"] input {
    border-radius: 12px !important;
    border: 1.5px solid #CBD5E1 !important;
    background-color: #FFFFFF !important;
    padding: 0.65rem 0.9rem !important;
    font-size: 0.95rem !important;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
div[data-testid="stTextInput"] input:focus {
    border: 2px solid #00A6CA !important;
    box-shadow: 0 0 0 3px rgba(0, 166, 202, 0.18) !important;
}

/* Status Pills */
.tc-pill {
    display: inline-block;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 0.74rem;
    font-weight: 600;
    margin-right: 6px;
    margin-bottom: 4px;
}
.tc-pill-green {
    background: #E3F6EC;
    color: #0E6F3C;
    border: 1px solid #B7E4CA;
}
.tc-pill-amber {
    background: #FEF3DC;
    color: #9A6000;
    border: 1px solid #F7D89C;
}
.tc-pill-red {
    background: #FDECEC;
    color: #B42318;
    border: 1px solid #F7C1BD;
}
.tc-pill-teal {
    background: #EBF7F9;
    color: #006B82;
    border: 1px solid #BAE6EF;
}
.tc-pill-navy {
    background: #E8EFF5;
    color: #063B5C;
    border: 1px solid #C5D5E3;
}

/* Impact Radar Dark-Navy Trigger Header & Diff Boxes */
.tc-radar-banner {
    background: linear-gradient(135deg, #063B5C 0%, #094D75 100%);
    color: #FFFFFF;
    padding: 18px 22px;
    border-radius: 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: 16px;
    box-shadow: 0 4px 12px rgba(6, 59, 92, 0.14);
}
/* KPI strip for Radar tab */
.tc-kpi-strip {
    display: flex;
    gap: 14px;
    margin-bottom: 16px;
    flex-wrap: nowrap;
}
.tc-kpi-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 14px 20px;
    flex: 1;
    box-shadow: 0 1px 4px rgba(6,59,92,0.04);
}
.tc-radar-diff-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    align-items: stretch;
    margin-top: 10px;
}
.tc-diff-box {
    background: #FFFDF8;
    border: 1px solid #F3DCA8;
    border-left: 4px solid #D97706;
    border-radius: 10px;
    padding: 12px 16px;
    font-size: 0.88rem;
    line-height: 1.5;
}
.tc-diff-box-new {
    background: #F0FDF4;
    border: 1px solid #BBF7D0;
    border-left: 4px solid #16A34A;
    border-radius: 10px;
    padding: 12px 16px;
    font-size: 0.88rem;
    line-height: 1.5;
}

/* RoleShield Dark-Navy Master Vault Summary Bar & Slide Grid Cards */
.tc-vault-banner {
    background: linear-gradient(135deg, #063B5C 0%, #094D75 100%);
    color: #FFFFFF;
    padding: 14px 20px;
    border-radius: 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 14px;
    box-shadow: 0 3px 10px rgba(6, 59, 92, 0.12);
}
.tc-slide-card {
    border-radius: 14px;
    padding: 14px 15px;
    min-height: 110px;
    height: 100%;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    margin-bottom: 12px;
    box-shadow: 0 2px 6px rgba(6, 59, 92, 0.04);
}
.tc-slide-general {
    background: #EBF7F9;
    border: 1.5px solid #99DCE8;
}
.tc-slide-restricted-ok {
    background: #FFFBEB;
    border: 1.5px solid #F59E0B;
}
.tc-slide-hidden {
    background: #FEF2F2;
    border: 1.5px dashed #DC2626;
    color: #991B1B;
}

/* SchemaLens Join Check Warning & Dark SQL Card */
.tc-join-warning {
    background: #FEF3DC;
    border: 1px solid #F59E0B;
    border-left: 5px solid #D97706;
    color: #78350F;
    border-radius: 12px;
    padding: 12px 16px;
    margin: 10px 0 14px 0;
    font-size: 0.9rem;
}
.tc-sql-card {
    background: #0F2537;
    color: #E2E8F0;
    border-radius: 14px;
    padding: 16px 20px;
    margin: 12px 0;
    border: 1px solid #1E3A52;
    box-shadow: 0 4px 12px rgba(15, 37, 55, 0.14);
}
.tc-sql-card-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
    padding-bottom: 8px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.12);
}
.tc-sql-pre {
    margin: 0;
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 0.86rem;
    line-height: 1.5;
    color: #E0F2FE;
    white-space: pre-wrap;
    overflow-x: auto;
}
.tc-table-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-top: 3px solid #00A6CA;
    border-radius: 12px;
    padding: 14px 16px;
    margin-bottom: 12px;
    min-height: 310px;
    height: 100%;
    box-shadow: 0 1px 4px rgba(6, 59, 92, 0.04);
}

/* GuardLLM Banners */
.tc-guard-masked {
    background: #FEF3DC;
    border: 1px solid #F3D18A;
    color: #854D0E;
    padding: 11px 15px;
    border-radius: 12px;
    margin-bottom: 12px;
    font-size: 0.88rem;
}
.tc-guard-blocked {
    background: #FDECEC;
    border: 1px solid #F4B4B4;
    color: #991B1B;
    padding: 14px 18px;
    border-radius: 12px;
    margin-bottom: 12px;
    font-weight: 600;
}

/* Claude-Inspired Editorial Chat Canvas & Floating Composer */
.tc-welcome-wrap {
    max-width: 740px;
    margin: 18px auto 14px auto;
    text-align: center;
}
.tc-tc-emblem {
    width: 44px;
    height: 44px;
    border-radius: 14px;
    background: linear-gradient(135deg, #063B5C 0%, #00A6CA 100%);
    color: #FFFFFF;
    font-weight: 800;
    font-size: 1rem;
    letter-spacing: 0.04em;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 6px 18px rgba(0, 166, 202, 0.22);
    margin-bottom: 12px;
}
.tc-tc-avatar {
    width: 28px;
    height: 28px;
    border-radius: 9px;
    background: linear-gradient(135deg, #063B5C 0%, #00A6CA 100%);
    color: #FFFFFF;
    font-weight: 800;
    font-size: 0.72rem;
    letter-spacing: 0.03em;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}

/* Smooth hover lift on starter & action buttons */
div.stButton > button {
    transition: all 0.18s ease !important;
}
div.stButton > button:hover {
    transform: translateY(-2px);
    border-color: #00A6CA !important;
    box-shadow: 0 6px 16px rgba(0, 166, 202, 0.12) !important;
}

/* User Message Bubble (soft ice right-aligned) */
.tc-chat-user-wrap {
    display: flex;
    justify-content: flex-end;
    margin: 10px 0 14px 0;
}
.tc-chat-user {
    background: #EBF5F8;
    color: #0F2537;
    border: 1px solid #D5ECF2;
    padding: 12px 18px;
    border-radius: 18px 18px 4px 18px;
    max-width: 78%;
    font-size: 0.94rem;
    line-height: 1.55;
    box-shadow: 0 1px 4px rgba(6, 59, 92, 0.05);
}

/* Editorial Assistant Card & Native st.container(border=True) styling */
[data-testid="stVerticalBlockBorderWrapper"] {
    background: #FFFFFF !important;
    border: 1px solid #E2E8F0 !important;
    border-radius: 16px !important;
    padding: 18px !important;
    box-shadow: 0 2px 10px rgba(6, 59, 92, 0.04) !important;
}
.tc-assistant-card {
    background: #FFFFFF;
    border: 1px solid #E6EEF4;
    border-radius: 16px;
    padding: 18px;
    margin-bottom: 14px;
    box-shadow: 0 2px 10px rgba(6, 59, 92, 0.04);
    transition: all 0.18s ease;
}
.tc-inline-cites-hdr {
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid #E2E8F0;
    font-size: 0.78rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #063B5C;
    margin-bottom: 6px;
}
.tc-inline-cite-label {
    font-size: 0.84rem;
    color: #0F2537;
    padding: 4px 0;
}
.tc-dialog-cite-highlight {
    background: #EBF7F9;
    border: 1.5px solid #00A6CA;
    border-radius: 14px;
    padding: 16px 18px;
    margin-bottom: 14px;
}
.tc-assistant-body {
    font-size: 0.95rem;
    line-height: 1.68;
    color: #0F2537;
}
/* Crisp Markdown typography & tables inside editorial assistant cards */
.stMarkdown p {
    line-height: 1.65;
    margin-bottom: 0.65rem;
}
.stMarkdown ul, .stMarkdown ol {
    padding-left: 1.35rem;
    margin: 0.35rem 0 0.75rem 0;
}
.stMarkdown li {
    margin-bottom: 0.38rem;
    line-height: 1.6;
}
.stMarkdown table {
    width: 100%;
    border-collapse: collapse;
    margin: 0.6rem 0 0.9rem 0;
    font-size: 0.88rem;
    border-radius: 10px;
    overflow: hidden;
    border: 1px solid #E2E8F0;
}
.stMarkdown th {
    background: #F1F6FA;
    color: #063B5C;
    font-weight: 700;
    text-align: left;
    padding: 8px 12px;
    border-bottom: 1.5px solid #CBD5E1;
}
.stMarkdown td {
    padding: 8px 12px;
    border-bottom: 1px solid #E2E8F0;
    color: #0F2537;
}
.stMarkdown code {
    background: #F1F5F9;
    color: #063B5C;
    padding: 1px 6px;
    border-radius: 5px;
    font-size: 0.85em;
}
.tc-assistant-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 10px;
}
.tc-assistant-footer {
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px solid #F1F5F9;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    font-size: 0.78rem;
    color: #64748B;
}
.tc-cite-chip {
    display: inline-block;
    background: #E6F6F9;
    color: #006B82;
    border: 1px solid #B6E4EE;
    border-radius: 999px;
    padding: 0 6px;
    font-size: 0.74rem;
    font-weight: 700;
    margin: 0 2px;
    vertical-align: 0.06em;
}

/* Tier 2 General Financial Provenance Banner */
.tc-tier2-notice {
    background: #FFFBEB;
    border: 1px solid #FDE68A;
    border-left: 3px solid #D97706;
    color: #92400E;
    border-radius: 10px;
    padding: 8px 12px;
    margin-bottom: 12px;
    font-size: 0.8rem;
    line-height: 1.45;
}

/* Callout variants for RoleShield Block & Out-of-Scope KB Refusal */
.tc-callout-roleshield {
    background: #FEF2F2;
    border: 1px solid #FECACA;
    border-left: 4px solid #DC2626;
    border-radius: 14px;
    padding: 16px 20px;
    margin-bottom: 14px;
    color: #7F1D1D;
}
.tc-callout-oos {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-left: 4px solid #64748B;
    border-radius: 14px;
    padding: 16px 20px;
    margin-bottom: 14px;
    color: #334155;
}

/* Sticky Sources Inspector Rail & Relevance Bar */
.tc-sources-sticky {
    position: sticky;
    top: 1rem;
}
.tc-rel-track {
    width: 100%;
    height: 4px;
    background: #E2E8F0;
    border-radius: 999px;
    overflow: hidden;
    margin: 6px 0 8px 0;
}
.tc-rel-fill {
    height: 100%;
    background: linear-gradient(90deg, #00A6CA 0%, #063B5C 100%);
    border-radius: 999px;
}

/* Floating Glass Bottom Composer (st.chat_input) */
[data-testid="stChatInput"] > div {
    background: rgba(255, 255, 255, 0.92) !important;
    backdrop-filter: blur(12px) !important;
    border-radius: 16px !important;
    border: 1.5px solid #CBD5E1 !important;
    box-shadow: 0 8px 24px rgba(6, 59, 92, 0.08) !important;
    transition: all 0.18s ease !important;
}
[data-testid="stChatInput"] > div:focus-within {
    border-color: #00A6CA !important;
    box-shadow: 0 0 0 3px rgba(0, 166, 202, 0.16), 0 8px 24px rgba(6, 59, 92, 0.08) !important;
}
.tc-composer-trust {
    text-align: center;
    font-size: 0.74rem;
    color: #64748B;
    margin-top: 6px;
}

/* Compact AI Usage Bar (live streaming + saved answer footer) */
.tc-ai-usage-wrap {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 6px;
    padding: 4px 10px;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 999px;
    font-size: 0.74rem;
    color: #475569;
}
.tc-ai-usage-label {
    font-weight: 600;
    color: #063B5C;
}
.tc-ai-usage-track {
    width: 88px;
    height: 6px;
    background: #E2E8F0;
    border-radius: 999px;
    overflow: hidden;
    flex-shrink: 0;
}
.tc-ai-usage-fill {
    height: 100%;
    border-radius: 999px;
    background: linear-gradient(90deg, #00A6CA 0%, #063B5C 100%);
    transition: width 0.25s ease;
}
.tc-ai-usage-fill.tc-usage-low {
    background: linear-gradient(90deg, #10B981 0%, #00A6CA 100%);
}
.tc-ai-usage-fill.tc-usage-high {
    background: linear-gradient(90deg, #F59E0B 0%, #D97706 100%);
}
@keyframes tcUsageSlide {
    0% { transform: translateX(-60%); }
    100% { transform: translateX(160%); }
}
.tc-ai-usage-fill-live {
    width: 45%;
    height: 100%;
    border-radius: 999px;
    background: linear-gradient(90deg, #00A6CA 0%, #063B5C 100%);
    animation: tcUsageSlide 1.15s ease-in-out infinite;
}
.tc-ai-usage-meta {
    color: #475569;
    font-variant-numeric: tabular-nums;
}

/* Claude-style Synapse AI Typing Dots (#00A6CA) */
@keyframes pulseDot {
    0%, 80%, 100% { transform: scale(0.65); opacity: 0.35; }
    40% { transform: scale(1.0); opacity: 1; }
}
.tc-typing-indicator {
    display: inline-flex;
    align-items: center;
    gap: 10px;
    padding: 8px 2px;
    color: #475569;
    font-size: 0.88rem;
    font-weight: 500;
}
.tc-typing-dots {
    display: inline-flex;
    align-items: center;
    gap: 5px;
}
.tc-typing-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #00A6CA;
    display: inline-block;
    animation: pulseDot 1.3s ease-in-out infinite;
}
.tc-typing-dot:nth-child(2) { animation-delay: 0.18s; }
.tc-typing-dot:nth-child(3) { animation-delay: 0.36s; }

/* Smooth Shimmer Skeleton Cards (Impact Radar & SchemaLens SQL) */
@keyframes shimmer {
    0% { background-position: -450px 0; }
    100% { background-position: 450px 0; }
}
.tc-shimmer-card {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 14px;
    padding: 18px 20px;
    margin: 10px 0 14px 0;
    box-shadow: 0 2px 8px rgba(6, 59, 92, 0.04);
}
.tc-shimmer-label {
    font-size: 0.84rem;
    font-weight: 600;
    color: #007A8C;
    margin-bottom: 12px;
}
.tc-shimmer-line {
    height: 12px;
    border-radius: 6px;
    margin-bottom: 10px;
    background: linear-gradient(90deg, #EEF4F8 25%, #E0ECF3 50%, #EEF4F8 75%);
    background-size: 900px 100%;
    animation: shimmer 1.35s infinite linear;
}
.tc-shimmer-line:last-child {
    margin-bottom: 0;
}
</style>
"""


def render_typing_indicator_html(status_text: str = "Verifying with GuardLLM & RoleShield...") -> str:
    """Return HTML for the Claude-style 3 pulsing TransUnion-teal dots indicator."""
    import html

    return (
        '<div class="tc-typing-indicator">'
        '<span class="tc-typing-dots">'
        '<span class="tc-typing-dot"></span>'
        '<span class="tc-typing-dot"></span>'
        '<span class="tc-typing-dot"></span>'
        "</span>"
        f"<span>{html.escape(status_text)}</span>"
        "</div>"
    )


def render_shimmer_skeleton_html(label: str = "Analyzing with Synapse AI...") -> str:
    """Return HTML for a light-slate shimmer skeleton card while Groq completes."""
    import html

    return (
        '<div class="tc-shimmer-card">'
        f'<div class="tc-shimmer-label">{html.escape(label)}</div>'
        '<div class="tc-shimmer-line" style="width: 92%;"></div>'
        '<div class="tc-shimmer-line" style="width: 78%;"></div>'
        '<div class="tc-shimmer-line" style="width: 60%;"></div>'
        "</div>"
    )


def rerun_fragment() -> None:
    """Rerun only the active @st.fragment when inside a fragment rerun, else fall back to app rerun."""
    from streamlit.errors import StreamlitAPIException

    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        st.rerun()


def inject_styles() -> None:
    """Inject Bloomfire-inspired TransUnion CIBIL CSS into the Streamlit page."""
    st.markdown(BLOOMFIRE_CSS, unsafe_allow_html=True)
