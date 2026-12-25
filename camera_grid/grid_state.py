"""Camera grid interactive state and per-area tracking."""

from dataclasses import dataclass
from enum import Enum, auto

import bpy
from bpy.types import Operator


class _DragState(Enum):
    IDLE = auto()
    SWITCH_PRESSED = auto()
    SWITCH_DRAGGING = auto()
    SELECT_PRESSED = auto()
    SELECT_DRAGGING = auto()
    SCROLLBAR_DRAGGING = auto()


@dataclass
class AreaGridState:
    """Area-specific interactive state for a camera grid."""

    target_area_pointer: int
    target_region_pointer: int
    scroll_px: float = -1.0
    last_active_index: int = -1
    mouse_in_grid: bool = False
    hovered_tile: int | None = None
    scrollbar_hovered: bool = False
    plus_button_hovered: bool = False
    plus_button_pressed: bool = False
    list_button_hovered: bool = False
    list_button_pressed: bool = False
    filter_button_hovered: bool = False
    filter_button_pressed: bool = False
    enabled: bool = True


class GridState:
    """Encapsulates all interactive and UI state for the camera grid."""

    handler: object | None = None
    window_operators: dict[int, Operator] = {}

    # Track states for each active 3D Viewport area pointer
    areas: dict[int, AreaGridState] = {}

    drag_state: _DragState = _DragState.IDLE
    drag_tile: int = -1
    drag_last_tile: int = -1
    drag_last_scroll_time: float = 0.0
    drag_select_value: bool = False
    drag_scroll_grab: float = 0.0

    @classmethod
    def reset(cls, *, clear_areas: bool = True):
        # The draw handler is intentionally kept: it is installed once at
        # registration and only removed on unload, so newly opened areas are
        # still seeded (from show_by_default) after a full cleanup. Area
        # states are kept when clear_areas is False so an explicitly closed
        # area is not re-seeded from show_by_default on the next redraw.
        cls.window_operators.clear()
        if clear_areas:
            cls.areas.clear()
        cls.drag_state = _DragState.IDLE
        cls.drag_tile = -1
        cls.drag_last_tile = -1
        cls.drag_last_scroll_time = 0.0
        cls.drag_select_value = False
        cls.drag_scroll_grab = 0.0


def _show_by_default() -> bool:
    """Return whether newly created area states should start enabled."""
    try:
        prefs = bpy.context.preferences.addons.get(__package__).preferences
        return bool(prefs.settings.show_by_default)
    except (KeyError, AttributeError, ReferenceError):
        return False


def _live_view3d_pointers() -> set[int] | None:
    """Return pointers of every VIEW_3D area in all screens, or None if unavailable."""
    try:
        screens = bpy.data.screens
    except (AttributeError, ReferenceError):
        return None
    pointers: set[int] = set()
    for screen in screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            try:
                pointers.add(area.as_pointer())
            except ReferenceError:
                continue
    return pointers


def _ensure_area_states():
    """Register AreaGridState for any VIEW_3D area that lacks one.

    New states start enabled only when show_by_default is on; existing states
    are left untouched, so toggling the preference never flips open or closed
    areas. States for areas that no longer exist are pruned, so a recycled
    pointer still counts as a newly opened area.
    """
    show_by_default = _show_by_default()
    if not show_by_default and (not GridState.areas or not any(s.enabled for s in GridState.areas.values())):
        return
    window_manager = bpy.context.window_manager
    if not window_manager:
        return
    for window in window_manager.windows:
        if not window or not window.screen:
            continue
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            ptr = area.as_pointer()
            if ptr in GridState.areas:
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if not region:
                continue
            GridState.areas[ptr] = AreaGridState(
                target_area_pointer=ptr,
                target_region_pointer=region.as_pointer(),
                enabled=show_by_default,
            )
    if GridState.areas and (live := _live_view3d_pointers()) is not None:
        for ptr in [ptr for ptr in GridState.areas if ptr not in live]:
            del GridState.areas[ptr]
