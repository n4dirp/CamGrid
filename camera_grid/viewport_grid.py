"""Camera grid interaction, operators, and lifecycle management."""

import logging
import math
import time

import bpy
from bpy.app.handlers import persistent
from bpy.props import StringProperty
from bpy.types import Context, Event, Operator

from .gpu_draw import _release_shaders
from .grid_draw import _draw_grid
from .grid_layout import (
    PANEL_PADDING,
    GridLayout,
    ScrollbarLayout,
    _compute_grid_layout,
    _get_scrollbar_layout,
    _get_tile_at_mouse,
    _is_mouse_in_filter_button,
    _is_mouse_in_grid,
    _is_mouse_in_list_button,
    _is_mouse_in_plus_button,
)
from .grid_preview import ThumbnailManager, _depsgraph_update_post_handler, refresh_thumbnail_cache
from .grid_state import AreaGridState, GridState, _DragState, _ensure_area_states
from .helpers import _get_header_heights, _get_left_right_overlap, _get_ui_scale, redraw_ui
from .menus import _apply_switch_action, _open_camera_list_menu, _open_filter_menu, _set_active_camera
from .menus import classes as menu_classes

logger = logging.getLogger(__package__)


def _get_area_and_region_under_mouse(context: Context, event: Event):
    window = getattr(context, "window", None)
    if not window:
        return None, None
    mouse_x, mouse_y = event.mouse_x, event.mouse_y
    for area in window.screen.areas:
        if area.x <= mouse_x <= area.x + area.width and area.y <= mouse_y <= area.y + area.height:
            for region in area.regions:
                if (
                    region.type == "WINDOW"
                    and region.x <= mouse_x <= region.x + region.width
                    and region.y <= mouse_y <= region.y + region.height
                ):
                    return area, region
    return None, None


# Largest cursor drift, in pixels, still counted as a double click.
_DOUBLE_CLICK_DISTANCE: int = 5

# camzoom at which the camera view renders the camera framing 1:1. The camera
# view zoom factor is CAMERA_PARAM_ZOOM_INIT_CAMOB / zoom_to_fac(camzoom); this
# value makes that ratio 1.0 so the view matches the render framing.
CAMERA_VIEW_NEUTRAL_ZOOM: float = 50.0 * (2.0 - math.sqrt(2.0))


class _DoubleClickTracker:
    """Remember the last camera-button press to detect a double click.

    The second press reaches the modal as a plain PRESS, so the gesture is
    detected from memory across presses. A match resets the memory so a
    triple click does not fire the rename twice.
    """

    __slots__ = ("_area_ptr", "_index", "_time", "_x", "_y")

    def __init__(self) -> None:
        """Initialize no remembered press."""
        self._index: int | None = None
        self._area_ptr: int | None = None
        self._time: float = 0.0
        self._x: float = 0.0
        self._y: float = 0.0

    def clear(self) -> None:
        """Forget the remembered press."""
        self._index = None
        self._area_ptr = None
        self._time = 0.0
        self._x = 0.0
        self._y = 0.0

    def is_double_click(self, context: Context, area, index: int, mouse_x: float, mouse_y: float) -> bool:
        """Return True when *index* was pressed again within the double-click time."""
        now = time.perf_counter()
        timeout = float(context.preferences.inputs.mouse_double_click_time) / 1000.0
        area_ptr = area.as_pointer() if area is not None else None
        is_double = (
            self._index == index
            and self._area_ptr == area_ptr
            and now - self._time <= timeout
            and abs(mouse_x - self._x) <= _DOUBLE_CLICK_DISTANCE
            and abs(mouse_y - self._y) <= _DOUBLE_CLICK_DISTANCE
        )
        if is_double:
            self.clear()
        else:
            self._index = index
            self._area_ptr = area_ptr
            self._time = now
            self._x = mouse_x
            self._y = mouse_y
        return is_double


# ------------------------------------------------------------------------
#    Interaction Helpers
# ------------------------------------------------------------------------


# Camera targeted by the pending rename dialog, set by the double-click gesture.
_rename_camera_target: bpy.types.Object | None = None


def _rename_camera(context: Context, area, region, cam) -> None:
    """Open the rename dialog for *cam* under this viewport's context."""
    global _rename_camera_target
    _rename_camera_target = cam
    try:
        with context.temp_override(window=context.window, area=area, region=region):
            bpy.ops.camgrid.rename_camera("INVOKE_DEFAULT")
    except (RuntimeError, ReferenceError) as error:
        _rename_camera_target = None
        logger.debug("rename camera: %s", error)


def _get_select_button(prefs) -> str:
    """Return the mouse button that selects cameras."""
    return "RIGHTMOUSE" if prefs.settings.use_right_click_select else "LEFTMOUSE"


def _action_switch_camera(layout: GridLayout, tile_index: int, context=None, area=None, region=None):
    context = context or bpy.context
    if 0 <= tile_index < len(layout.cameras):
        _set_active_camera(context, layout.cameras[tile_index], area)
    _apply_switch_action(context, area, region)


def _action_select_camera(layout: GridLayout, tile_index: int):
    cam = layout.cameras[tile_index]
    try:
        cam.select_set(GridState.drag_select_value)
        if GridState.drag_select_value:
            bpy.context.view_layer.objects.active = cam
    except RuntimeError:
        pass
    redraw_ui("VIEW_3D", area_pointer=layout.area_pointer)


def _drag_tile_action(layout: GridLayout, mx: float, my: float, ref_index: int, action_fn) -> int:
    if (tile_index := _get_tile_at_mouse(layout, mx, my)) is not None and tile_index != ref_index:
        action_fn(layout, tile_index)
        return tile_index
    return ref_index


def _copy_camera_settings(src, dst):
    """Copy framing-relevant settings from a source camera datablock to a new one."""
    dst.type = src.type
    dst.lens = src.lens
    dst.lens_unit = src.lens_unit
    dst.angle = src.angle
    dst.sensor_width = src.sensor_width
    dst.sensor_height = src.sensor_height
    dst.sensor_fit = src.sensor_fit
    dst.ortho_scale = src.ortho_scale
    dst.shift_x = src.shift_x
    dst.shift_y = src.shift_y
    dst.clip_start = src.clip_start
    dst.clip_end = src.clip_end


def _add_camera_from_view(context, area, region=None):
    """Create a new camera matching the current viewport view and link it to the source collection."""
    if not area or area.type != "VIEW_3D":
        return

    from mathutils import Vector

    rv3d = area.spaces.active.region_3d

    # Push the current state so the camera creation is undoable (Ctrl+Z reverts it).
    try:
        bpy.ops.ed.undo_push(message="Add Camera")
    except RuntimeError:
        pass

    # Create new camera data and object
    cam_data = bpy.data.cameras.new(name="Camera")
    cam_obj = bpy.data.objects.new(name="Camera", object_data=cam_data)

    if rv3d.view_perspective == "CAMERA":
        # In camera view: copy the displayed camera's world matrix.
        space = area.spaces.active
        display_cam = None
        if getattr(space, "use_local_camera", False) and space.camera:
            display_cam = space.camera
        elif context.scene.camera:
            display_cam = context.scene.camera
        if display_cam:
            cam_obj.matrix_world = display_cam.matrix_world.copy()
            _copy_camera_settings(display_cam.data, cam_data)
    else:
        # In orbit view: compute from view parameters.
        # view_rotation * (0,0,1) points away from the pivot; the camera looks back at it.
        cam_obj.location = rv3d.view_location + rv3d.view_rotation @ Vector((0, 0, rv3d.view_distance))
        cam_obj.rotation_mode = "QUATERNION"
        cam_obj.rotation_quaternion = rv3d.view_rotation

        lens = area.spaces.active.lens
        if rv3d.view_perspective == "ORTHO":
            cam_data.type = "ORTHO"
            sensor_size = max(cam_data.sensor_width, cam_data.sensor_height)
            # The viewport's orthographic view plane spans twice the camera's ortho
            # scale at render time (BKE_camera_params_from_view3d applies a 2x zoom),
            # so double the scale to capture the framing the viewport was showing.
            cam_data.ortho_scale = 2.0 * rv3d.view_distance * sensor_size / lens
        else:
            # The viewport widens its perspective field of view by 2x relative to a
            # camera lens of the same value (CAMERA_PARAM_ZOOM_INIT_PERSP). Halve the
            # lens so the camera captures the framing the viewport was showing.
            cam_data.lens = lens / 2.0

        # Reset the camera-view zoom and offset to neutral so the camera view shows
        # the captured framing instead of a zoomed or offset version.
        rv3d.view_camera_zoom = CAMERA_VIEW_NEUTRAL_ZOOM
        rv3d.view_camera_offset = (0.0, 0.0)

    # Link to the source collection or scene collection
    props = context.scene.camgrid_props
    target_collection = props.source_collection if props else None
    if target_collection:
        target_collection.objects.link(cam_obj)
    else:
        context.scene.collection.objects.link(cam_obj)

    # Set as the scene camera
    context.scene.camera = cam_obj


# ------------------------------------------------------------------------
#    API
# ------------------------------------------------------------------------


def is_grid_active(context: Context | None = None) -> bool:
    if GridState.handler is None:
        return False
    if context is None:
        return True
    if area := getattr(context, "area", None):
        state = GridState.areas.get(area.as_pointer())
        return state is not None and state.enabled
    return False


def _cancel_interaction(context):
    """Cancel the interactive grid modal operator for the given window immediately."""
    win_ptr = context.window.as_pointer()
    op = GridState.window_operators.pop(win_ptr, None)
    if op and hasattr(op, "_timer"):
        try:
            context.window_manager.event_timer_remove(op._timer)
        except Exception:
            pass


def _install_draw_handler():
    """Install the POST_PIXEL draw handler once, for the add-on's lifetime."""
    if GridState.handler is None:
        GridState.handler = bpy.types.SpaceView3D.draw_handler_add(_draw_grid, (), "WINDOW", "POST_PIXEL")


def _full_cleanup(*, clear_areas: bool = True):
    """Reset state, keeping the draw handler so new areas can be seeded.

    Pass clear_areas=False when the last grid was explicitly toggled off, so
    its disabled area states survive and show_by_default does not re-open it.
    """
    ThumbnailManager.invalidate()
    ThumbnailManager.local_view_key = None
    GridState.reset(clear_areas=clear_areas)


@persistent
def _load_post_handler(_dummy):
    """Clear thumbnail cache and grid state when a new blend file is loaded."""
    _full_cleanup()


def toggle_grid(context: Context):
    area = getattr(context, "area", None)
    if area is None or area.type != "VIEW_3D":
        return
    curr_area_ptr = area.as_pointer()
    state = GridState.areas.get(curr_area_ptr)

    if state and state.enabled:
        state.enabled = False
        if not any(s.enabled for s in GridState.areas.values()):
            _cancel_interaction(context)
            _full_cleanup(clear_areas=False)
        redraw_ui("VIEW_3D", area_pointer=curr_area_ptr)
        return

    # Ensure all areas are registered but enable this one
    _ensure_area_states()

    state = GridState.areas.get(curr_area_ptr)
    if state:
        state.enabled = True
    else:
        region = getattr(context, "region", None)
        GridState.areas[curr_area_ptr] = AreaGridState(
            target_area_pointer=curr_area_ptr,
            target_region_pointer=region.as_pointer() if region else 0,
            enabled=True,
        )

    _install_draw_handler()

    if context.window.as_pointer() not in GridState.window_operators:
        try:
            bpy.ops.camgrid.interactive_grid("INVOKE_DEFAULT")
        except Exception:
            pass

    redraw_ui("VIEW_3D", area_pointer=curr_area_ptr)


# ------------------------------------------------------------------------
#    Operators
# ------------------------------------------------------------------------


class CAMGRID_OT_toggle_grid(Operator):
    bl_idname = "camgrid.toggle_grid"
    bl_label = "Camera Grid Overlay"
    bl_description = (
        "Toggle the camera grid overlay.\n\n"
        "Shortcuts (Over-Grid):\n"
        "Click / Wheel / Arrows - Switch camera.\n"
        "Double-Click - Rename camera.\n"
        "Click+Drag - Quick-switch through cameras.\n"
        "Select+Drag - Paint-select cameras.\n"
        "Ctrl+Wheel - Resize tiles.\n"
        "Ctrl+Shift+1/2/3 - Switch display mode.\n"
        "F5 - Refresh previews."
    )
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def execute(self, context):
        toggle_grid(context)
        return {"FINISHED"}


class CAMGRID_OT_interactive_grid(Operator):
    bl_idname = "camgrid.interactive_grid"
    bl_label = "Interactive Camera Grid"

    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        self._timer = context.window_manager.event_timer_add(0.5, window=context.window)
        context.window_manager.modal_handler_add(self)
        self._target_window_ptr = context.window.as_pointer()
        GridState.window_operators[self._target_window_ptr] = self
        self._clicks = _DoubleClickTracker()
        return {"RUNNING_MODAL"}

    def modal(self, context: Context, event: Event):
        win_ptr = context.window.as_pointer()
        if GridState.window_operators.get(win_ptr) is not self:
            if hasattr(self, "_timer"):
                context.window_manager.event_timer_remove(self._timer)
            return {"CANCELLED"}

        if not GridState.areas or not any(s.enabled for s in GridState.areas.values()):
            GridState.window_operators.pop(win_ptr, None)
            if hasattr(self, "_timer"):
                context.window_manager.event_timer_remove(self._timer)
            return {"CANCELLED"}

        if event.type == "TIMER":
            return {"PASS_THROUGH"}

        # Dynamically discover which viewport the mouse is currently moving within
        area, region = _get_area_and_region_under_mouse(context, event)

        if not area or not region or area.as_pointer() not in GridState.areas:
            if event.value == "RELEASE" and GridState.drag_state != _DragState.IDLE:
                GridState.drag_state = _DragState.IDLE
                GridState.drag_tile = -1
                GridState.drag_last_tile = -1
            if event.type == "MOUSEMOVE" or event.value == "RELEASE":
                for area_state in GridState.areas.values():
                    if (
                        area_state.plus_button_pressed
                        or area_state.list_button_pressed
                        or area_state.filter_button_pressed
                    ):
                        area_state.plus_button_pressed = False
                        area_state.list_button_pressed = False
                        area_state.filter_button_pressed = False
                        redraw_ui("VIEW_3D", area_pointer=area_state.target_area_pointer)
            return {"PASS_THROUGH"}

        state = GridState.areas[area.as_pointer()]
        event_type = event.type

        mx = event.mouse_x - region.x
        my = event.mouse_y - region.y

        match event_type:
            case "ESC" if event.value == "PRESS":
                prefs = context.preferences.addons.get(__package__).preferences
                if prefs.settings.use_escape_to_close:
                    layout = _compute_grid_layout(context, area=area, region=region)
                    if layout and _is_mouse_in_grid(layout, mx, my):
                        with context.temp_override(window=context.window, area=area, region=region):
                            toggle_grid(context)
                        return {"CANCELLED"}
                return {"PASS_THROUGH"}

            case "MOUSEMOVE":
                return self._handle_mousemove(context, event, state, area, region, mx, my)

            case "LEFTMOUSE" | "RIGHTMOUSE" if event.value == "PRESS":
                return self._handle_mouse_press(context, event, event_type, state, area, region, mx, my)

            case "LEFTMOUSE" | "RIGHTMOUSE" if event.value == "RELEASE":
                return self._handle_mouse_release(context, event, event_type, state, area, region, mx, my)

            case "WHEELUPMOUSE" | "WHEELDOWNMOUSE":
                return self._handle_wheel(context, event, event_type, state, area, region, mx, my)

            case "LEFT_ARROW" | "RIGHT_ARROW" | "UP_ARROW" | "DOWN_ARROW" if event.value == "PRESS":
                return self._handle_arrow(context, event, event_type, state, area, region, mx, my)

            case "F5" if event.value == "PRESS":
                layout = _compute_grid_layout(context, area=area, region=region)
                if layout and _is_mouse_in_grid(layout, mx, my):
                    prefs = context.preferences.addons.get(__package__).preferences
                    if prefs.settings.display_mode == "THUMBNAILS":
                        try:
                            bpy.ops.camgrid.refresh_previews("INVOKE_DEFAULT")
                        except Exception:
                            pass
                    return {"RUNNING_MODAL"}
                return {"PASS_THROUGH"}

            case "ONE" | "TWO" | "THREE" if event.value == "PRESS" and event.ctrl and event.shift:
                return self._handle_display_mode_switch(context, event, event_type, state, area, region, mx, my)
            case _:
                return {"PASS_THROUGH"}

    def _update_scrollbar_scroll(self, layout: GridLayout, sb: ScrollbarLayout, my: float, state: AreaGridState):
        """Scroll the grid so the dragged scrollbar thumb tracks the cursor.

        The scroll is a pixel offset, so the thumb glides continuously instead
        of snapping to row boundaries; `GridState.drag_scroll_grab` holds the
        cursor-to-thumb-edge distance captured at press, which keeps the grab
        point stable.
        """
        travel = sb.track_h - sb.thumb_h
        if travel <= 0:
            return
        thumb_y = my - GridState.drag_scroll_grab
        t = max(0.0, min(1.0, (thumb_y - sb.track_bottom) / travel))
        new_scroll = (1.0 - t) * sb.scroll_max_px
        if state.scroll_px != new_scroll:
            state.scroll_px = new_scroll
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)

    def _handle_mousemove(
        self, context: Context, event: Event, state: AreaGridState, area, region, mx: float, my: float
    ):
        layout = _compute_grid_layout(context, area=area, region=region)
        if layout:
            in_grid = _is_mouse_in_grid(layout, mx, my)
            hovered = _get_tile_at_mouse(layout, mx, my)

            sb_hovered = False
            if GridState.drag_state == _DragState.SCROLLBAR_DRAGGING:
                sb_hovered = True
            elif sb := _get_scrollbar_layout(layout):
                if sb.hit_left <= mx <= sb.hit_right and sb.track_bottom <= my <= sb.track_top:
                    sb_hovered = True

            if sb_hovered:
                hovered = None

            # Track button hover state
            plus_hovered = _is_mouse_in_plus_button(layout, mx, my)
            list_hovered = _is_mouse_in_list_button(layout, mx, my)
            filter_hovered = _is_mouse_in_filter_button(layout, mx, my)

            needs_redraw = False
            if in_grid != state.mouse_in_grid:
                state.mouse_in_grid = in_grid
                needs_redraw = True

            if hovered != state.hovered_tile:
                state.hovered_tile = hovered
                needs_redraw = True

            if sb_hovered != state.scrollbar_hovered:
                state.scrollbar_hovered = sb_hovered
                needs_redraw = True

            if plus_hovered != state.plus_button_hovered:
                state.plus_button_hovered = plus_hovered
                needs_redraw = True

            if list_hovered != state.list_button_hovered:
                state.list_button_hovered = list_hovered
                needs_redraw = True

            if filter_hovered != state.filter_button_hovered:
                state.filter_button_hovered = filter_hovered
                needs_redraw = True

            # A press stays visual only while the cursor remains over its button.
            if state.plus_button_pressed and not plus_hovered:
                state.plus_button_pressed = False
                needs_redraw = True
            if state.list_button_pressed and not list_hovered:
                state.list_button_pressed = False
                needs_redraw = True
            if state.filter_button_pressed and not filter_hovered:
                state.filter_button_pressed = False
                needs_redraw = True

            if needs_redraw:
                redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
        elif (
            state.mouse_in_grid
            or state.hovered_tile is not None
            or state.scrollbar_hovered
            or state.plus_button_hovered
            or state.list_button_hovered
            or state.filter_button_hovered
            or state.plus_button_pressed
            or state.list_button_pressed
            or state.filter_button_pressed
        ):
            state.mouse_in_grid = False
            state.hovered_tile = None
            state.plus_button_hovered = False
            state.list_button_hovered = False
            state.filter_button_hovered = False
            state.plus_button_pressed = False
            state.list_button_pressed = False
            state.filter_button_pressed = False
            if GridState.drag_state != _DragState.SCROLLBAR_DRAGGING:
                state.scrollbar_hovered = False
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)

        if GridState.drag_state == _DragState.IDLE:
            return {"PASS_THROUGH"}

        match GridState.drag_state:
            case _DragState.SCROLLBAR_DRAGGING if layout:
                if sb := _get_scrollbar_layout(layout):
                    self._update_scrollbar_scroll(layout, sb, my, state)
            case _DragState.SWITCH_PRESSED if layout:
                if (t := _get_tile_at_mouse(layout, mx, my)) is not None and t != GridState.drag_tile:
                    GridState.drag_state = _DragState.SWITCH_DRAGGING
                    GridState.drag_last_tile = t
                    _action_switch_camera(layout, t, context, area, region)
            case _DragState.SWITCH_DRAGGING if layout:
                GridState.drag_last_tile = _drag_tile_action(
                    layout,
                    mx,
                    my,
                    GridState.drag_last_tile,
                    lambda cam_idx, idx: _action_switch_camera(cam_idx, idx, context, area, region),
                )
            case _DragState.SELECT_PRESSED if layout:
                if (t := _get_tile_at_mouse(layout, mx, my)) is not None and t != GridState.drag_tile:
                    GridState.drag_state = _DragState.SELECT_DRAGGING
                    GridState.drag_last_tile = t
                    _action_select_camera(layout, t)
            case _DragState.SELECT_DRAGGING if layout:
                GridState.drag_last_tile = _drag_tile_action(
                    layout, mx, my, GridState.drag_last_tile, _action_select_camera
                )

        if (
            GridState.drag_state in (_DragState.SWITCH_DRAGGING, _DragState.SELECT_DRAGGING)
            and layout
            and layout.total_rows > layout.visible_rows
        ):
            now = time.monotonic()
            if (
                my < layout.content_bottom
                and state.scroll_px < layout.scroll_max_px
                and now - GridState.drag_last_scroll_time > 0.12
            ):
                state.scroll_px = min(state.scroll_px + layout.row_pitch, layout.scroll_max_px)
                GridState.drag_last_scroll_time = now
                redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            elif my > layout.content_top and state.scroll_px > 0.0 and now - GridState.drag_last_scroll_time > 0.12:
                state.scroll_px = max(state.scroll_px - layout.row_pitch, 0.0)
                GridState.drag_last_scroll_time = now
                redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)

        return {"RUNNING_MODAL"}

    def _handle_mouse_press(
        self, context: Context, event: Event, event_type: str, state: AreaGridState, area, region, mx: float, my: float
    ):
        if GridState.drag_state != _DragState.IDLE:
            return {"RUNNING_MODAL"}
        layout = _compute_grid_layout(context, area=area, region=region)
        if not layout:
            return {"PASS_THROUGH"}

        if sb := _get_scrollbar_layout(layout):
            if (
                event_type == "LEFTMOUSE"
                and sb.hit_left <= mx <= sb.hit_right
                and sb.track_bottom <= my <= sb.track_top
            ):
                GridState.drag_state = _DragState.SCROLLBAR_DRAGGING
                # Grab the thumb where the cursor holds it; a press on the bare
                # track centers the thumb on the cursor as before.
                GridState.drag_scroll_grab = (
                    my - sb.thumb_y if sb.thumb_y <= my <= sb.thumb_y + sb.thumb_h else sb.thumb_h / 2.0
                )
                self._update_scrollbar_scroll(layout, sb, my, state)
                return {"RUNNING_MODAL"}

        tile_index = _get_tile_at_mouse(layout, mx, my)
        if tile_index is not None:
            cam = layout.cameras[tile_index]
            prefs = context.preferences.addons.get(__package__).preferences
            if event_type == _get_select_button(prefs):
                GridState.drag_state, GridState.drag_tile, GridState.drag_last_tile = (
                    _DragState.SELECT_PRESSED,
                    tile_index,
                    -1,
                )
                GridState.drag_select_value = not cam.select_get()
                try:
                    cam.select_set(GridState.drag_select_value)
                    if GridState.drag_select_value:
                        context.view_layer.objects.active = cam
                except RuntimeError:
                    pass
                redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
                return {"RUNNING_MODAL"}

            # A second press on the same camera button within the
            # double-click time renames it instead of switching again.
            if self._clicks.is_double_click(context, area, tile_index, mx, my):
                _rename_camera(context, area, region, cam)
                return {"RUNNING_MODAL"}

            GridState.drag_state, GridState.drag_tile, GridState.drag_last_tile = (
                _DragState.SWITCH_PRESSED,
                tile_index,
                -1,
            )
            if cam != layout.active_camera:
                _set_active_camera(context, cam, area)
            _apply_switch_action(context, area, region)

            return {"RUNNING_MODAL"}

        # Check button presses: mark pressed; the actions run on release.
        if _is_mouse_in_filter_button(layout, mx, my):
            state.filter_button_pressed = True
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        if _is_mouse_in_list_button(layout, mx, my):
            state.list_button_pressed = True
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        if _is_mouse_in_plus_button(layout, mx, my):
            state.plus_button_pressed = True
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        if _is_mouse_in_grid(layout, mx, my):
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def _handle_mouse_release(
        self, context: Context, event: Event, event_type: str, state: AreaGridState, area, region, mx: float, my: float
    ):
        # Execute the filter button action on release while still over the button.
        if state.filter_button_pressed:
            state.filter_button_pressed = False
            layout = _compute_grid_layout(context, area=area, region=region)
            if layout and _is_mouse_in_filter_button(layout, mx, my):
                _open_filter_menu(context, area, region)
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        # Execute the list button action on release while still over the button.
        if state.list_button_pressed:
            state.list_button_pressed = False
            layout = _compute_grid_layout(context, area=area, region=region)
            if layout and _is_mouse_in_list_button(layout, mx, my):
                _open_camera_list_menu(context, area, region)
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        # Execute the plus button action on release while still over the button.
        if state.plus_button_pressed:
            state.plus_button_pressed = False
            layout = _compute_grid_layout(context, area=area, region=region)
            if layout and _is_mouse_in_plus_button(layout, mx, my):
                _add_camera_from_view(context, area, region)
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        prefs = context.preferences.addons.get(__package__).preferences
        select_button = _get_select_button(prefs)
        switch_button = "RIGHTMOUSE" if select_button == "LEFTMOUSE" else "LEFTMOUSE"
        if (
            (
                GridState.drag_state in (_DragState.SWITCH_PRESSED, _DragState.SWITCH_DRAGGING)
                and event_type == switch_button
            )
            or (
                GridState.drag_state in (_DragState.SELECT_PRESSED, _DragState.SELECT_DRAGGING)
                and event_type == select_button
            )
            or (GridState.drag_state == _DragState.SCROLLBAR_DRAGGING and event_type == "LEFTMOUSE")
        ):
            GridState.drag_state, GridState.drag_tile, GridState.drag_last_tile = (
                _DragState.IDLE,
                -1,
                -1,
            )
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def _handle_wheel(
        self, context: Context, event: Event, event_type: str, state: AreaGridState, area, region, mx: float, my: float
    ):
        if GridState.drag_state != _DragState.IDLE:
            return {"RUNNING_MODAL"}
        layout = _compute_grid_layout(context, area=area, region=region)
        if not layout or not _is_mouse_in_grid(layout, mx, my):
            return {"PASS_THROUGH"}

        prefs = context.preferences.addons.get(__package__).preferences

        if event.ctrl:
            delta = 8 if event_type == "WHEELUPMOUSE" else -8
            if prefs.settings.display_mode == "THUMBNAILS":
                prefs.settings.preview_size = max(64, min(512, prefs.settings.preview_size + delta))
            elif prefs.settings.display_mode == "DOTS":
                return {"RUNNING_MODAL"}
            else:
                prefs.settings.tile_size = max(60, min(512, prefs.settings.tile_size + delta))
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        should_scroll = event.shift != (prefs.settings.wheel_mode == "SCROLL")

        if sb := _get_scrollbar_layout(layout):
            if sb.hit_left <= mx <= sb.hit_right and sb.track_bottom <= my <= sb.track_top:
                should_scroll = True

        if should_scroll:
            if layout.scroll_max_px > 0.0:
                old_scroll = state.scroll_px
                step = layout.row_pitch if event_type == "WHEELDOWNMOUSE" else -layout.row_pitch
                state.scroll_px = max(0.0, min(old_scroll + step, layout.scroll_max_px))
                if state.scroll_px != old_scroll:
                    redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
            return {"RUNNING_MODAL"}

        delta = 1 if event_type == "WHEELUPMOUSE" else -1
        if layout.active_index < 0:
            new_idx = 0 if delta > 0 else layout.total_cameras - 1
        elif prefs.settings.use_camera_cycling:
            new_idx = (layout.active_index + delta) % layout.total_cameras
        else:
            new_idx = max(0, min(layout.total_cameras - 1, layout.active_index + delta))

        if new_idx != layout.active_index and 0 <= new_idx < layout.total_cameras:
            _set_active_camera(context, layout.cameras[new_idx], area)
            _apply_switch_action(context, area, region)
        return {"RUNNING_MODAL"}

    def _handle_arrow(
        self, context: Context, event: Event, event_type: str, state: AreaGridState, area, region, mx: float, my: float
    ):
        if GridState.drag_state != _DragState.IDLE:
            return {"RUNNING_MODAL"}
        layout = _compute_grid_layout(context, area=area, region=region)
        if not layout or not _is_mouse_in_grid(layout, mx, my):
            return {"PASS_THROUGH"}

        idx = layout.active_index
        tot, cols = layout.total_cameras, layout.columns

        prefs = context.preferences.addons.get(__package__).preferences

        if idx < 0:
            new_idx = 0 if event_type in ("RIGHT_ARROW", "DOWN_ARROW") else tot - 1
        else:
            match event_type:
                case "LEFT_ARROW":
                    new_idx = (idx - 1 + tot) % tot if prefs.settings.use_camera_cycling else max(0, idx - 1)
                case "RIGHT_ARROW":
                    new_idx = (idx + 1) % tot if prefs.settings.use_camera_cycling else min(tot - 1, idx + 1)
                case "UP_ARROW":
                    new_idx = idx - cols if idx - cols >= 0 else idx
                case "DOWN_ARROW":
                    new_idx = idx + cols if idx + cols < tot else idx

        if new_idx != idx and 0 <= new_idx < tot:
            _set_active_camera(context, layout.cameras[new_idx], area)
            _apply_switch_action(context, area, region)
        return {"RUNNING_MODAL"}

    def _handle_display_mode_switch(
        self, context: Context, event: Event, event_type: str, state: AreaGridState, area, region, mx: float, my: float
    ):
        if GridState.drag_state != _DragState.IDLE:
            return {"RUNNING_MODAL"}
        layout = _compute_grid_layout(context, area=area, region=region)
        if not layout or not _is_mouse_in_grid(layout, mx, my):
            return {"PASS_THROUGH"}
        prefs = context.preferences.addons.get(__package__).preferences
        new_type = {"ONE": "DOTS", "TWO": "TILES", "THREE": "THUMBNAILS"}[event_type]
        if prefs.settings.display_mode != new_type:
            prefs.settings.display_mode = new_type
            redraw_ui("VIEW_3D", area_pointer=state.target_area_pointer)
        return {"RUNNING_MODAL"}


class CAMGRID_OT_refresh_previews(Operator):
    bl_idname = "camgrid.refresh_previews"
    bl_label = "Refresh Previews"
    bl_description = "Clear the camera preview thumbnail cache and regenerate them"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        refresh_thumbnail_cache(force=True)
        return {"FINISHED"}


class CAMGRID_OT_rename_camera(Operator):
    """Rename the camera targeted by the double-click gesture through a dialog."""

    bl_idname = "camgrid.rename_camera"
    bl_label = "Rename Camera"
    bl_description = "Rename the camera"
    # UNDO only, without REGISTER: the rename stays undoable, but Blender does
    # not register the operator, so no "Adjust Last Operation" panel appears
    # after the dialog confirms.
    bl_options = {"UNDO"}

    new_name: StringProperty(name="Object Name", default="")
    new_data_name: StringProperty(name="Data Name", default="")

    def invoke(self, context: Context, _event: Event):
        """Pre-fill the dialog with the camera's object and data names and open it."""
        global _rename_camera_target
        cam = _rename_camera_target
        if cam is None:
            return {"CANCELLED"}
        try:
            self.new_name = cam.name
            self.new_data_name = cam.data.name if cam.data else ""
        except ReferenceError:
            _rename_camera_target = None
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self)

    def cancel(self, context: Context) -> None:
        """Clear the rename target when the dialog is dismissed without confirming."""
        global _rename_camera_target
        _rename_camera_target = None

    def draw(self, context: Context) -> None:
        """Draw the object and data name fields; the dialog's OK button runs execute."""
        col = self.layout.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(self, "new_name", text="Object Name")
        col.prop(self, "new_data_name", text="Data Name")

    def execute(self, context: Context):
        """Store the entered text as the camera's object and data names."""
        global _rename_camera_target
        cam = _rename_camera_target
        _rename_camera_target = None
        if cam is None:
            return {"CANCELLED"}
        try:
            if cam.data is None:
                return {"CANCELLED"}
            name = self.new_name.strip()
            data_name = self.new_data_name.strip()
            if not name or not data_name:
                return {"CANCELLED"}
            cam.name = name
            cam.data.name = data_name
        except ReferenceError:
            return {"CANCELLED"}
        redraw_ui("VIEW_3D")
        return {"FINISHED"}


class CAMGRID_OT_frame_camera(Operator):
    bl_idname = "camgrid.frame_camera"
    bl_label = "Frame Camera"
    bl_description = "Fit camera view to the viewport with margins"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return (
            context.area is not None
            and context.area.type == "VIEW_3D"
            and getattr(getattr(context, "space_data", None), "region_3d", None) is not None
            and context.scene.camera is not None
        )

    def execute(self, context):
        region = next((r for r in context.area.regions if r.type == "WINDOW"), None)
        if not region or region.height <= 0 or region.width <= 0:
            return {"CANCELLED"}

        prefs = context.preferences.addons.get(__package__).preferences

        rv3d = context.space_data.region_3d
        if rv3d.view_perspective != "CAMERA":
            try:
                bpy.ops.view3d.view_camera("EXEC_DEFAULT")
            except Exception:
                pass

        layout = _compute_grid_layout(context, area=context.area, region=region) if is_grid_active(context) else None
        scale = layout.scale if layout else _get_ui_scale()

        header_top = header_bottom = 0
        if prefs.settings.use_frame_header_margin:
            try:
                header_top, header_bottom = _get_header_heights(context.area)
            except (ReferenceError, AttributeError):
                header_top = header_bottom = 0
        grid_reserves_bottom = layout is not None and prefs.settings.use_frame_grid_padding
        bottom_reserve = 0 if grid_reserves_bottom else header_bottom
        # Mirror _draw_background_panel top edge, then add user padding.
        grid_top = (
            (
                layout.origin_y
                + layout.grid_offset_y
                + layout.height_for_rows(layout.visible_rows)
                + PANEL_PADDING * scale
                + prefs.settings.frame_bottom_padding * scale
            )
            if layout and prefs.settings.use_frame_grid_padding
            else prefs.settings.frame_bottom_padding * scale + bottom_reserve
        )

        top_margin = prefs.settings.frame_top_padding * scale + header_top
        grid_frac = min(0.6, grid_top / float(region.height))

        left_overlap, right_overlap = _get_left_right_overlap(context.area)
        if not prefs.settings.use_frame_toolbar_margin:
            left_overlap = 0
        if not prefs.settings.use_frame_sidebar_margin:
            right_overlap = 0
        avail_w = max(
            1.0,
            float(region.width) - left_overlap - right_overlap - prefs.settings.frame_horizontal_padding * scale,
        )
        avail_vh = max(1.0, (1.0 - grid_frac) * float(region.height) - top_margin)

        try:
            bpy.ops.view3d.view_center_camera("EXEC_DEFAULT")
        except Exception:
            pass

        z_base = float(rv3d.view_camera_zoom)
        sqrt2_100 = math.sqrt(2.0) / 100.0
        zf_base = max(0.01, (sqrt2_100 * z_base + 1.0) ** 2)

        r = context.scene.render
        c_asp = (r.resolution_x * r.pixel_aspect_x) / (r.resolution_y * r.pixel_aspect_y) if r.resolution_y > 0 else 1.0
        v_asp = float(region.width) / float(region.height)

        fw, fh = (
            (float(region.width), float(region.width) / c_asp)
            if c_asp > v_asp
            else (float(region.height) * c_asp, float(region.height))
        )
        s = min(avail_w / fw, avail_vh / fh, 1.0)
        if prefs.settings.use_custom_frame_size:
            s = min(s, prefs.settings.custom_frame_width / fw, prefs.settings.custom_frame_height / fh)

        rv3d.view_camera_zoom = max(-29.9, (1.0 / sqrt2_100) * (math.sqrt(zf_base * s) - 1.0)) if s < 1.0 else z_base
        zf_final = (sqrt2_100 * rv3d.view_camera_zoom + 1.0) ** 2

        rv3d.view_camera_offset[0] = ((right_overlap - left_overlap) / 2.0) / (zf_final * float(region.width))
        rv3d.view_camera_offset[1] = -((grid_top - top_margin) / 2.0) / (zf_final * float(region.height))
        return {"FINISHED"}


class CAMGRID_OT_restore_grid_keymap(Operator):
    """Restore the default Camera Grid keymap shortcuts in the user keyconfig."""

    bl_idname = "camgrid.restore_grid_keymap"
    bl_label = "Restore Default Shortcuts"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        wm = context.window_manager
        kc = wm.keyconfigs.user
        if not kc:
            return False
        km = kc.keymaps.get("3D View")
        if km:
            return (
                km.keymap_items.get("camgrid.toggle_grid") is None
                or km.keymap_items.get("camgrid.frame_camera") is None
            )
        return True

    def execute(self, context):
        wm = context.window_manager
        kc = wm.keyconfigs.user
        km = kc.keymaps.get("3D View")
        if not km:
            km = kc.keymaps.new(name="3D View", space_type="VIEW_3D")
        if km.keymap_items.get("camgrid.toggle_grid") is None:
            km.keymap_items.new("camgrid.toggle_grid", type="C", value="PRESS", alt=True, shift=True)
        if km.keymap_items.get("camgrid.frame_camera") is None:
            km.keymap_items.new("camgrid.frame_camera", type="HOME", value="PRESS", shift=True)
        return {"FINISHED"}


class CAMGRID_OT_open_preferences(Operator):
    """Show the add-on preferences page."""

    bl_idname = "camgrid.open_preferences"
    bl_label = "Open Preferences"
    bl_description = "Open the add-on preferences panel"

    def execute(self, context: Context) -> set[str]:
        bpy.ops.screen.userpref_show()
        context.preferences.active_section = "ADDONS"
        context.window_manager.addon_search = "Camera Grid"
        return {"FINISHED"}


classes = (
    CAMGRID_OT_toggle_grid,
    CAMGRID_OT_interactive_grid,
    CAMGRID_OT_refresh_previews,
    CAMGRID_OT_rename_camera,
    CAMGRID_OT_frame_camera,
    CAMGRID_OT_restore_grid_keymap,
    CAMGRID_OT_open_preferences,
    *menu_classes,
)


def register():
    bpy.app.handlers.depsgraph_update_post.append(_depsgraph_update_post_handler)
    bpy.app.handlers.load_post.append(_load_post_handler)
    _install_draw_handler()
    _ensure_area_states()


def unregister():
    ThumbnailManager.cancel_auto_refresh()
    try:
        bpy.app.handlers.depsgraph_update_post.remove(_depsgraph_update_post_handler)
    except ValueError:
        pass
    try:
        bpy.app.handlers.load_post.remove(_load_post_handler)
    except ValueError:
        pass
    ThumbnailManager.invalidate()
    ThumbnailManager.local_view_key = None
    if GridState.handler is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(GridState.handler, "WINDOW")
        except (ValueError, AttributeError):
            pass
        GridState.handler = None
    GridState.reset()
    _release_shaders()
