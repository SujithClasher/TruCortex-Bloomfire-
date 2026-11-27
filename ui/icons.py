"""Crisp enterprise vector SVG icon helpers (Lucide-style) for HTML UI components."""

from __future__ import annotations

_SVG_PATHS: dict[str, str] = {
    "shield_check": (
        '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
        '<path d="m9 12 2 2 4-4"/>'
    ),
    "shield_alert": (
        '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
        '<path d="M12 8v4"/><path d="M12 16h.01"/>'
    ),
    "ban": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="m4.9 4.9 14.2 14.2"/>'
    ),
    "lock": (
        '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/>'
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
    ),
    "alert_triangle": (
        '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/>'
        '<path d="M12 9v4"/><path d="M12 17h.01"/>'
    ),
    "zap": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "database": (
        '<ellipse cx="12" cy="5" rx="9" ry="3"/>'
        '<path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/>'
        '<path d="M3 12c0 1.66 4 3 9 3s9-1.34 9-3"/>'
    ),
}


def svg_icon(name: str, size: int = 15, color: str = "currentColor") -> str:
    """Return an aligned inline SVG icon string for HTML cards, pills, and banners."""
    paths = _SVG_PATHS.get(name, _SVG_PATHS["check"])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" '
        f'style="vertical-align:-0.18em; margin-right:5px; flex-shrink:0;">{paths}</svg>'
    )


def svg_status_dot(connected: bool, amber_when_off: bool = False) -> str:
    """Return a crisp vector status dot indicator (green, amber, or red)."""
    color = "#16A34A" if connected else ("#D97706" if amber_when_off else "#DC2626")
    return (
        f'<span style="display:inline-block; width:8px; height:8px; border-radius:50%; '
        f'background:{color}; margin-right:6px; vertical-align:middle;"></span>'
    )
