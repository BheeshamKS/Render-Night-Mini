"""Line icon geometry on a 16 px grid.

Every icon uses the same 1.5 px stroke, round caps and round joins.  Colours
are injected by ``ui.theme``; this module holds geometry only.
"""

from __future__ import annotations

ICONS: dict[str, str] = {
    "chevron-right": '<path d="M6 3.5 L10.5 8 L6 12.5"/>',
    "chevron-down": '<path d="M3.5 6 L8 10.5 L12.5 6"/>',
    "plus": '<path d="M8 3.5 V12.5 M3.5 8 H12.5"/>',
    "x": '<path d="M4.5 4.5 L11.5 11.5 M11.5 4.5 L4.5 11.5"/>',
    "folder": '<path d="M2.5 4.5 H6 L7.5 6 H13.5 V11.5 H2.5 Z"/>',
    "undo": (
        '<path d="M5.5 4 L2.5 6.5 L5.5 9"/>'
        '<path d="M3 6.5 H8.5 A3.5 3.5 0 0 1 12 10 V11.5"/>'
    ),
    "grip": (
        '<circle cx="5.5" cy="4" r="1.1" fill="{color}" stroke="none"/>'
        '<circle cx="10.5" cy="4" r="1.1" fill="{color}" stroke="none"/>'
        '<circle cx="5.5" cy="8" r="1.1" fill="{color}" stroke="none"/>'
        '<circle cx="10.5" cy="8" r="1.1" fill="{color}" stroke="none"/>'
        '<circle cx="5.5" cy="12" r="1.1" fill="{color}" stroke="none"/>'
        '<circle cx="10.5" cy="12" r="1.1" fill="{color}" stroke="none"/>'
    ),
    "play": '<path d="M5.5 3.5 L12 8 L5.5 12.5 Z"/>',
    "pause": '<path d="M5.5 4 V12 M10.5 4 V12"/>',
    "stop": '<rect x="4.5" y="4.5" width="7" height="7" rx="1"/>',
    "check": '<path d="M3.5 8.5 L6.5 11.5 L12.5 4.5"/>',
    "alert": (
        '<path d="M8 2.8 L13.8 12.8 H2.2 Z"/>'
        '<path d="M8 6.3 V9.2"/>'
        '<circle cx="8" cy="11" r="0.8" fill="{color}" stroke="none"/>'
    ),
}


def svg_markup(name: str, color: str, size: int = 16) -> str:
    """Return an SVG document for one icon, coloured with ``color``."""

    body = ICONS[name].format(color=color)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 16 16" fill="none" stroke="{color}" stroke-width="1.5" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
