"""Camera grid layout computation and hit-testing."""

from dataclasses import dataclass

import blf
import bpy
from bpy.types import Context, Region

from .grid_state import AreaGridState, GridState
from .helpers import (
    _build_info_parts,
    _camera_anim_flags,
    _edge_center,
    _get_asset_shelf_height,
    _get_bottom_header_height,
    _get_left_right_overlap,
    _get_ui_scale,
    _optimize_grid_columns,
    _theme,
)

# ------------------------------------------------------------------------
#    Constants
# ------------------------------------------------------------------------

DOT_WIDTH = 18
DOT_HEIGHT = 12
DOTS_TILE_GAP = 4
DOTS_GROUP_TILE_GAP = 3
DOTS_COLLECTION_CARD_GAP = 3
TILE_HEIGHT = 20
TILE_GAP = 3
GROUP_TILE_GAP = 1
ROW_GAP = 4
PLUS_BUTTON_GAP = 4
PANEL_PADDING = 5
PANEL_RADIUS_SCALE = 1.1
BOTTOM_MARGIN = 31
HORIZONTAL_PADDING = 30
SHADOW_OFFSET = 1

GRID_TOP_SAFE_ZONE = 140

SCROLLBAR_WIDTH = 4
SCROLLBAR_WIDTH_HOVER = 8
SCROLLBAR_MIN_THUMB = 8

FONT_SIZE = 11
COLLECTION_FONT_SIZE = 9
COLLECTION_BAR_HEIGHT = 12
COLLECTION_CARD_GAP = 1
COLLECTION_ICON_GAP = 2
DOTS_COLLECTION_BAR_HEIGHT = 3
FONT_ID = 0
BADGE_FONT_ID = 0
INFO_TEXT_OFFSET_Y = 23
INFO_TEXT_TOP_GAP = 10
INFO_VALUE_GAP = 6
# Matches Blender's VIEW3D_OVERLAY_LINEHEIGHT (widget font points x 1.6).
STATS_LINE_HEIGHT_FACTOR = 1.6
ICON_SIZE = 16
STATUS_SIZE = TILE_HEIGHT

PLUS_BUTTON_SIZE = 20

# The down-arrow chevron fills half of its PNG's width, so the drawn canvas
# is twice the chevron's visual width; the arrow keeps a small right-edge
# padding, like the menu buttons in the Node Marks overlay.
ARROW_CANVAS_RATIO = 2.0
FILTER_ARROW_PADDING = 2

ADD_BUTTON_LABEL = "Add Camera"
LABEL_PADDING = 6
LABEL_ICON_GAP = 5
LABEL_TEXT_PADDING = 20


# ------------------------------------------------------------------------
#    Dataclasses (Layouts)
# ------------------------------------------------------------------------


@dataclass(slots=True, kw_only=True)
class GridLayout:
    """Stores precomputed geometry and metrics for the grid layout."""

    cameras: list[bpy.types.Object]
    total_cameras: int
    columns: int
    start_index: int
    end_index: int
    first_visible_row: int
    scroll_px: float
    scroll_frac: float
    scroll_max_px: float
    origin_x: float
    origin_y: float
    tw: float
    th: float
    gap: float
    radius: float
    panel_radius: float
    scale: float
    region: Region
    active_camera: bpy.types.Object | None
    active_object: bpy.types.Object | None
    active_index: int
    local_view_active: bool
    local_view_filtered: bool
    total_rows: int
    font_size: int
    info_offset_y: float
    footer_on_top: bool
    footer_multiline: bool
    info_line_limit: int
    grid_offset_y: float
    grid_width: float
    grid_alignment: str
    visible_rows: int
    effective_max_rows: int
    left_overlap: float
    right_overlap: float
    area_pointer: int
    hovered_tile: int | None
    scrollbar_hovered: bool
    plus_button_hovered: bool
    plus_button_pressed: bool
    list_button_hovered: bool
    list_button_pressed: bool
    filter_button_hovered: bool
    filter_button_pressed: bool
    show_camera_buttons: bool
    show_list_button: bool
    show_add_button: bool
    show_filter_button: bool
    master_alpha: float
    collection_bar_h: float
    collection_card_gap: float
    row_gap: float
    row_pitch: float
    tile_offsets: list[float]
    tile_widths: list[float]
    single_collection: bool
    collection_bar_text: bool

    @property
    def bar_offset(self) -> float:
        """Return the distance from the grid origin to the bottom tile row."""
        return self.collection_card_gap + self.collection_bar_h

    @property
    def content_bottom(self) -> float:
        """Return the y of the scrollable content area's bottom edge."""
        return self.origin_y + self.grid_offset_y

    @property
    def content_top(self) -> float:
        """Return the y of the scrollable content area's top edge."""
        return self.content_bottom + self.height_for_rows(self.effective_max_rows)

    def height_for_rows(self, rows: int) -> float:
        """Return the height of *rows* tile rows, including any collection card below them."""
        if rows <= 0:
            return 0.0
        return rows * self.row_pitch - self.row_gap + (self.bar_offset if self.single_collection else 0.0)

    def tile_width(self, index: int) -> float:
        """Return the width of the tile at *index* in the camera list."""
        if 0 <= index < len(self.tile_widths):
            return self.tile_widths[index]
        return self.tw

    def row_bottom_y(self, row: int) -> float:
        """Return the y of the bottom edge of the tile row at *row* in the camera list.

        The result carries the sub-row scroll fraction, so a partially
        scrolled row sits between its slot edges and the content area clips it.
        """
        return (
            self.origin_y
            + self.grid_offset_y
            + self.bar_offset
            + (self.visible_rows - 1 - (row - self.first_visible_row)) * self.row_pitch
            + self.scroll_frac
        )


@dataclass(slots=True, kw_only=True)
class ScrollbarLayout:
    """Stores precomputed geometry and metrics for the scrollbar."""

    track_right: float
    track_bottom: float
    track_top: float
    track_h: float
    thumb_y: float
    thumb_h: float
    hit_left: float
    hit_right: float
    scroll_max_px: float


# ------------------------------------------------------------------------
#    Layout Computations
# ------------------------------------------------------------------------


def _has_info_content(prefs) -> bool:
    if not prefs.settings.show_info_text:
        return False
    return (
        prefs.settings.show_active_camera_name
        or prefs.settings.show_camera_type
        or prefs.settings.show_camera_collection
        or prefs.settings.show_camera_lens
        or prefs.settings.show_camera_sensor
        or prefs.settings.show_camera_depth_of_field
        or prefs.settings.show_camera_clip
        or prefs.settings.show_camera_count
    )


def _is_redo_panel_visible(context: Context) -> bool:
    """Return True if the Adjust Last Operation panel is currently visible."""
    area = getattr(context, "area", None)
    if not area:
        return False
    for region in area.regions:
        if region.type == "HUD" and region.width > 1 and region.height > 1 and region.x > 0 and region.y > 0:
            return True
    return False


def _get_visible_collection_names(layer_collection) -> set[str]:
    """Return names of visible collections in a layer collection tree."""
    names = set()
    try:
        if not layer_collection.visible_get():
            return names
    except (AttributeError, ReferenceError):
        return names

    names.add(layer_collection.collection.name)
    for child in layer_collection.children:
        names.update(_get_visible_collection_names(child))
    return names


def _is_camera_visible(cam, view_layer, space_data) -> bool:
    """Return whether a camera is visible in the given view layer and viewport."""
    try:
        if space_data is not None:
            return cam.visible_get(view_layer=view_layer, viewport=space_data)
        return cam.visible_get(view_layer=view_layer)
    except (AttributeError, ReferenceError, TypeError):
        return False


def _get_fallback_cameras(cameras, view_layer) -> list[bpy.types.Object]:
    """Return cameras visible without local-view isolation."""
    if view_layer is None:
        return cameras

    try:
        visible_collections = _get_visible_collection_names(view_layer.layer_collection)
    except (AttributeError, ReferenceError):
        return cameras

    result = []
    for cam in cameras:
        try:
            if not any(coll.name in visible_collections for coll in cam.users_collection):
                continue
            if cam.hide_get() or cam.hide_viewport:
                continue
        except RuntimeError:
            continue
        result.append(cam)
    return result


def _filter_cameras(cameras, prefs, view_layer, space_data):
    """Filter cameras for local view, returning cameras and local-view state flags."""
    local_view_active = bool(getattr(space_data, "local_view", None))
    if prefs.settings.show_hidden_cameras:
        return cameras, local_view_active, False

    if not local_view_active:
        visible_cameras = [cam for cam in cameras if _is_camera_visible(cam, view_layer, space_data)]
        return visible_cameras, False, False

    local_cameras = [cam for cam in cameras if _is_camera_visible(cam, view_layer, space_data)]
    if prefs.settings.follow_local_view and local_cameras:
        return local_cameras, True, True

    return _get_fallback_cameras(cameras, view_layer), True, False


def _update_scroll_to_active(
    state: AreaGridState,
    active_index: int,
    columns: int,
    effective_max_rows: int,
    max_scroll_px: float,
    row_pitch: float,
) -> None:
    """Advance the pixel scroll so the active camera's row stays visible."""
    if active_index >= 0:
        active_row = active_index // columns
        if active_index != state.last_active_index:
            if state.scroll_px < 0.0:
                state.scroll_px = max(0.0, (active_row - effective_max_rows // 2) * row_pitch)
            else:
                scroll_row = state.scroll_px / row_pitch
                if active_row < scroll_row:
                    state.scroll_px = active_row * row_pitch
                elif active_row >= scroll_row + effective_max_rows:
                    state.scroll_px = (active_row - effective_max_rows + 1) * row_pitch
        state.last_active_index = active_index
    else:
        if state.scroll_px < 0.0:
            state.scroll_px = 0.0
        state.last_active_index = -1

    state.scroll_px = max(0.0, min(state.scroll_px, max_scroll_px))


def _camera_collection_name(cam: bpy.types.Object) -> str:
    """Return the name of the first collection containing *cam*, or an empty string."""
    try:
        collections = cam.users_collection
        return collections[0].name if collections else ""
    except (AttributeError, ReferenceError):
        return ""


def _label_tile_width(
    cam: bpy.types.Object, max_width: float, font_size: int, scale: float, show_status_icons: bool
) -> float:
    """Return a label tile width fitted to the camera name, capped at *max_width*."""
    blf.size(FONT_ID, font_size)
    needed = blf.dimensions(FONT_ID, cam.name)[0] + LABEL_TEXT_PADDING * scale
    if show_status_icons:
        anim_flags = _camera_anim_flags(cam)
        icon_count = int(anim_flags[0]) + int(anim_flags[1])
        needed += icon_count * STATUS_SIZE * scale
    return min(needed, max_width)


def _row_tile_width(
    widths: list[float],
    names: list[str],
    start: int,
    count: int,
    gap: float,
    group_gap: float,
    use_collection_gaps: bool = True,
) -> float:
    """Return the width of one tile row, with tighter gaps inside a collection run."""
    width = sum(widths[start : start + count])
    for i in range(start + 1, start + count):
        width += group_gap if (use_collection_gaps and names[i] == names[i - 1]) else gap
    return width


def _max_row_width(
    widths: list[float],
    names: list[str],
    columns: int,
    total_cameras: int,
    gap: float,
    group_gap: float,
    use_collection_gaps: bool = True,
) -> float:
    """Return the width of the widest tile row for *columns* tiles per row."""
    if total_cameras < 1 or columns < 1:
        return 0.0
    return max(
        _row_tile_width(
            widths, names, r * columns, min(columns, total_cameras - r * columns), gap, group_gap, use_collection_gaps
        )
        for r in range((total_cameras + columns - 1) // columns)
    )


def _visible_tile_offsets(
    widths: list[float],
    names: list[str],
    start_index: int,
    end_index: int,
    columns: int,
    gap: float,
    group_gap: float,
    use_collection_gaps: bool = True,
) -> list[float]:
    """Return each visible tile's x offset within its row."""
    offsets: list[float] = []
    for i in range(start_index, end_index):
        if i % columns == 0 or not offsets:
            offsets.append(0.0)
        else:
            step_gap = group_gap if (use_collection_gaps and names[i] == names[i - 1]) else gap
            offsets.append(offsets[-1] + widths[i - 1] + step_gap)
    return offsets


def _compute_grid_layout(context: Context, area=None, region=None, scene=None) -> GridLayout | None:
    scene = scene or getattr(context, "scene", None)
    if not scene:
        return None
    props = getattr(scene, "camgrid_props", None)
    if not props:
        return None

    region = region or getattr(context, "region", None)
    area = area or getattr(context, "area", None)
    if not region or not area:
        return None

    try:
        area_ptr = area.as_pointer()
    except ReferenceError:
        return None

    state = GridState.areas.get(area_ptr)
    if not state or not state.enabled:
        return None

    if state.target_region_pointer:
        try:
            if region.as_pointer() != state.target_region_pointer:
                return None
        except ReferenceError:
            return None

    prefs = context.preferences.addons.get(__package__).preferences
    view_layer = getattr(context, "view_layer", None)
    space_data = area.spaces.active if area.type == "VIEW_3D" else None

    cam_col = props.source_collection
    source_objs = cam_col.objects if cam_col else bpy.data.objects
    cameras = sorted(
        (obj for obj in source_objs if obj.type == "CAMERA"),
        key=lambda o: (_camera_collection_name(o), o.name),
    )

    if view_layer is not None and not prefs.settings.show_hidden_cameras:
        cameras = [cam for cam in cameras if cam.name in view_layer.objects]

    cameras, local_view_active, local_view_filtered = _filter_cameras(cameras, prefs, view_layer, space_data)

    total_cameras = len(cameras)
    if total_cameras < 1 and not prefs.settings.show_add_button:
        return None

    scale = _get_ui_scale()
    try:
        shelf_height = _get_asset_shelf_height(area)
    except (ReferenceError, AttributeError):
        shelf_height = 0

    left_overlap, right_overlap = _get_left_right_overlap(area)
    bottom_header_height = _get_bottom_header_height(area)

    if prefs.settings.display_mode == "THUMBNAILS":
        render = scene.render
        aspect = (render.resolution_x * render.pixel_aspect_x) / (render.resolution_y * render.pixel_aspect_y)
        max_side = prefs.settings.preview_size
        preview_w, preview_h = (
            (max_side, round(max_side / aspect)) if aspect >= 1.0 else (round(max_side * aspect), max_side)
        )
        tw, th = preview_w * scale, preview_h * scale
        effective_max_rows = prefs.settings.preview_max_rows
    elif prefs.settings.display_mode == "DOTS":
        tw = DOT_WIDTH * scale
        th = DOT_HEIGHT * scale
        effective_max_rows = prefs.settings.dots_max_rows
    else:
        tw = prefs.settings.tile_size * scale
        th = TILE_HEIGHT * scale
        effective_max_rows = prefs.settings.max_rows

    is_dots = prefs.settings.display_mode == "DOTS"
    gap = DOTS_TILE_GAP * scale if is_dots else TILE_GAP * scale
    group_gap = DOTS_GROUP_TILE_GAP * scale if is_dots else GROUP_TILE_GAP * scale
    font_size = max(8, int(FONT_SIZE * scale))
    is_label_mode = prefs.settings.display_mode == "TILES"
    if is_label_mode and total_cameras:
        tile_widths = [
            _label_tile_width(cam, tw, font_size, scale, prefs.settings.show_status_icons) for cam in cameras
        ]
    else:
        tile_widths = [tw] * total_cameras
    bar_height = DOTS_COLLECTION_BAR_HEIGHT if prefs.settings.display_mode == "DOTS" else COLLECTION_BAR_HEIGHT
    collection_bar_h = bar_height * scale if prefs.settings.show_collection_bar and total_cameras >= 1 else 0.0
    card_gap_const = DOTS_COLLECTION_CARD_GAP if is_dots else COLLECTION_CARD_GAP
    collection_card_gap = card_gap_const * scale if collection_bar_h else 0.0
    card_offset = collection_card_gap + collection_bar_h
    collection_names_all = [_camera_collection_name(cam) for cam in cameras] if collection_bar_h else []
    single_collection = bool(
        collection_names_all
        and collection_names_all[0]
        and all(name == collection_names_all[0] for name in collection_names_all)
    )
    # With one shared collection the card sits under the bottom row only, so
    # rows separate by the tighter group gap instead of ROW_GAP.
    if single_collection:
        row_gap = group_gap
    elif collection_bar_h and not is_dots:
        row_gap = ROW_GAP * scale
    else:
        row_gap = gap
    single_card_offset = card_offset if single_collection else 0.0
    row_pitch = th + row_gap if single_collection else th + card_offset + row_gap
    widget_roundness = _theme("user_interface.wcol_regular.roundness", 0.4) * 12.0
    panel_roundness = _theme("user_interface.panel_roundness", 0.4) * 12.0
    tile_radius = widget_roundness * scale
    panel_radius_val = panel_roundness * PANEL_RADIUS_SCALE * scale
    has_info = _has_info_content(prefs)
    footer_on_top = has_info and prefs.settings.footer_position == "TOP"
    footer_multiline = footer_on_top and prefs.settings.footer_multiline
    bottom_margin = BOTTOM_MARGIN * scale + shelf_height + bottom_header_height
    if not has_info or footer_on_top:
        bottom_margin -= (INFO_TEXT_OFFSET_Y - 3) * scale
    if footer_multiline:
        info_line_count = len(_build_info_parts(prefs.settings, scene, scene.camera, cameras))
        info_line_height = FONT_SIZE * STATS_LINE_HEIGHT_FACTOR * scale
        info_reserve = INFO_TEXT_TOP_GAP * scale + max(0, info_line_count - 1) * info_line_height + font_size
        info_line_limit = info_line_count
    elif footer_on_top:
        info_reserve = (INFO_TEXT_OFFSET_Y - 3) * scale
        info_line_limit = 0
    else:
        info_reserve = 0.0
        info_line_limit = 0

    button_count = int(prefs.settings.show_list_button) + int(prefs.settings.show_add_button)
    show_camera_buttons = prefs.settings.show_camera_buttons
    camera_buttons_visible = show_camera_buttons and total_cameras >= 1
    show_filter_button = prefs.settings.show_filter_button
    # The filter button anchors before the switcher, so its slot reserves
    # width on the left of the grid block.
    filter_extent = (_filter_button_width(scale) + PLUS_BUTTON_GAP * scale) if show_filter_button else 0.0

    # Size the fit check against what is actually drawn: a tile row when the
    # camera buttons are shown, otherwise the action button row.
    if camera_buttons_visible:
        content_width = tw
    elif button_count:
        if total_cameras < 1 and prefs.settings.show_add_button:
            content_width = _plus_button_width(scale, total_cameras, max(8, int(FONT_SIZE * scale)))
            if prefs.settings.show_list_button:
                content_width += (PLUS_BUTTON_GAP + PLUS_BUTTON_SIZE) * scale
        else:
            content_width = (button_count * PLUS_BUTTON_SIZE + (button_count - 1) * PLUS_BUTTON_GAP) * scale
    else:
        content_width = 0.0
    tile_height = row_pitch - row_gap + single_card_offset if camera_buttons_visible else 0.0
    button_height = PLUS_BUTTON_SIZE * scale if button_count else 0.0
    if footer_multiline:
        # Yield info lines before the fit check can hide the whole overlay.
        info_space = float(region.height) - GRID_TOP_SAFE_ZONE - bottom_margin - max(tile_height, button_height)
        if info_reserve > info_space:
            headroom = info_space - INFO_TEXT_TOP_GAP * scale - font_size
            info_line_limit = max(0, min(info_line_count, int(headroom // info_line_height) + 1))
            if info_line_limit:
                info_reserve = INFO_TEXT_TOP_GAP * scale + max(0, info_line_limit - 1) * info_line_height + font_size
            else:
                info_reserve = 0.0
    min_region_height = bottom_margin + GRID_TOP_SAFE_ZONE + max(tile_height, button_height) + info_reserve
    min_region_width = left_overlap + right_overlap + HORIZONTAL_PADDING * scale + filter_extent + content_width
    if region.height < min_region_height or region.width < min_region_width:
        return None

    max_avail_height = float(region.height) - GRID_TOP_SAFE_ZONE - bottom_margin - info_reserve
    max_fit_rows = max(1, int((max_avail_height + row_gap - single_card_offset) / row_pitch))
    effective_max_rows = min(effective_max_rows, max_fit_rows)

    side_padding = (HORIZONTAL_PADDING * scale) / 2.0
    left_bound = left_overlap + side_padding
    if _is_redo_panel_visible(context):
        left_bound = max(left_bound, left_overlap + 300 * scale)
    right_bound = region.width - right_overlap - side_padding

    # Size against the full usable span first; CENTER shifts the panel from
    # the region center only when it would clip a bound (see _edge_center),
    # reducing the column count only when it cannot fit even shifted.
    max_available_width = max(0.0, right_bound - left_bound)

    if show_filter_button and camera_buttons_visible:
        max_available_width = max(0.0, max_available_width - filter_extent)

    if button_count:
        # Reserve room for the buttons on the right of the grid, past the
        # scrollbar hit zone when one is shown, so they always fit instead of
        # hiding when the grid fills the span.
        reserve = (button_count * (PLUS_BUTTON_SIZE + PLUS_BUTTON_GAP) + SCROLLBAR_WIDTH + 3) * scale
        max_available_width = max(0.0, max_available_width - reserve)

    column_width = sum(tile_widths) / len(tile_widths) if is_label_mode and tile_widths else tw
    max_cols = max(1, int(max_available_width / (column_width + gap)))
    max_cols_pref = (
        prefs.settings.preview_max_columns
        if prefs.settings.display_mode == "THUMBNAILS"
        else prefs.settings.dots_max_columns
        if prefs.settings.display_mode == "DOTS"
        else prefs.settings.max_columns
    )
    max_cols = min(max_cols, max_cols_pref)

    columns = _optimize_grid_columns(
        total_cameras, max_cols, effective_max_rows, max_available_width, column_width, gap
    )
    if is_label_mode and total_cameras:
        width_names = collection_names_all if collection_bar_h else [""] * total_cameras
        while (
            columns > 1
            and _max_row_width(tile_widths, width_names, columns, total_cameras, gap, group_gap, bool(collection_bar_h))
            > max_available_width
        ):
            columns -= 1
    active_camera = scene.camera
    active_object = view_layer.objects.active if view_layer else None
    active_index = cameras.index(active_camera) if active_camera in cameras else -1

    total_rows = (total_cameras + columns - 1) // columns
    max_scroll_px = max(0.0, (total_rows - effective_max_rows) * row_pitch)

    _update_scroll_to_active(state, active_index, columns, effective_max_rows, max_scroll_px, row_pitch)
    scroll_px = state.scroll_px
    first_visible_row = int(scroll_px // row_pitch)
    scroll_frac = scroll_px - first_visible_row * row_pitch
    # A scrolled row peeks into the content area from below, so the drawn range
    # spans one extra row while a fraction of a row is scrolled.
    last_visible_row = min(total_rows, first_visible_row + effective_max_rows + (1 if scroll_frac > 0.0 else 0))

    start_index = first_visible_row * columns
    end_index = min(total_cameras, last_visible_row * columns)
    width_names = collection_names_all if collection_bar_h else [""] * total_cameras
    tile_offsets = _visible_tile_offsets(
        tile_widths, width_names, start_index, end_index, columns, gap, group_gap, bool(collection_bar_h)
    )
    grid_width = _max_row_width(
        tile_widths, width_names, columns, total_cameras, gap, group_gap, bool(collection_bar_h)
    )

    visible_rows = min(effective_max_rows, total_rows)
    if not show_camera_buttons:
        start_index = end_index = 0
        visible_rows = 0
        grid_width = 0.0
        tile_offsets = []
    grid_height = max(0.0, visible_rows * row_pitch - row_gap + (single_card_offset if visible_rows else 0.0))
    if _is_button_column(prefs.settings.show_list_button, prefs.settings.show_add_button, grid_height, scale):
        buttons_height = (2 * PLUS_BUTTON_SIZE + PLUS_BUTTON_GAP) * scale
    else:
        buttons_height = PLUS_BUTTON_SIZE * scale if button_count else 0.0
    # Center the buttons in the content box so they, which can be taller than
    # a short grid, share the same vertical center.
    grid_offset_y = (max(grid_height, buttons_height) - grid_height) / 2.0

    # The buttons always sit on the right, so their extent (gap + button,
    # past the scrollbar hit zone when one is shown) counts toward the
    # grid's right edge for RIGHT and CENTER.
    button_extent = 0.0
    if button_count:
        if total_cameras < 1:
            button_extent = (
                _plus_button_width(scale, total_cameras, max(8, int(FONT_SIZE * scale)))
                if prefs.settings.show_add_button
                else PLUS_BUTTON_SIZE * scale
            )
            if prefs.settings.show_list_button and prefs.settings.show_add_button:
                button_extent += (PLUS_BUTTON_GAP + PLUS_BUTTON_SIZE) * scale
        elif not show_camera_buttons:
            button_extent = (button_count * PLUS_BUTTON_SIZE + (button_count - 1) * PLUS_BUTTON_GAP) * scale
        else:
            if _is_button_column(prefs.settings.show_list_button, prefs.settings.show_add_button, grid_height, scale):
                button_extent = (PLUS_BUTTON_GAP + PLUS_BUTTON_SIZE) * scale
            else:
                button_extent = button_count * (PLUS_BUTTON_GAP + PLUS_BUTTON_SIZE) * scale
            if total_rows > effective_max_rows:
                button_extent += (SCROLLBAR_WIDTH + 3) * scale

    match prefs.settings.alignment:
        case "LEFT":
            origin_x = round(left_bound + filter_extent)
        case "RIGHT":
            origin_x = round(right_bound - grid_width - button_extent)
        case _:
            # Center the filter button, the grid, and the action buttons as one
            # unit, so the buttons never flip sides when the panel shifts
            # against a bound.
            origin_x = round(
                _edge_center(region.width / 2.0, filter_extent + grid_width + button_extent, left_bound, right_bound)
                + filter_extent
            )

    return GridLayout(
        cameras=cameras,
        total_cameras=total_cameras,
        columns=columns,
        start_index=start_index,
        end_index=end_index,
        first_visible_row=first_visible_row,
        scroll_px=scroll_px,
        scroll_frac=scroll_frac,
        scroll_max_px=max_scroll_px,
        origin_x=origin_x,
        origin_y=bottom_margin,
        tw=tw,
        th=th,
        gap=gap,
        radius=tile_radius,
        panel_radius=panel_radius_val,
        scale=scale,
        region=region,
        active_camera=active_camera,
        active_object=active_object,
        active_index=active_index,
        local_view_active=local_view_active,
        local_view_filtered=local_view_filtered,
        total_rows=total_rows,
        font_size=font_size,
        info_offset_y=INFO_TEXT_OFFSET_Y * scale,
        footer_on_top=footer_on_top,
        footer_multiline=footer_multiline,
        info_line_limit=info_line_limit,
        grid_offset_y=grid_offset_y,
        grid_width=grid_width,
        grid_alignment=prefs.settings.alignment,
        visible_rows=visible_rows,
        effective_max_rows=effective_max_rows,
        left_overlap=left_overlap,
        right_overlap=right_overlap,
        area_pointer=area_ptr,
        hovered_tile=state.hovered_tile,
        scrollbar_hovered=state.scrollbar_hovered,
        plus_button_hovered=state.plus_button_hovered,
        plus_button_pressed=state.plus_button_pressed,
        list_button_hovered=state.list_button_hovered,
        list_button_pressed=state.list_button_pressed,
        filter_button_hovered=state.filter_button_hovered,
        filter_button_pressed=state.filter_button_pressed,
        show_camera_buttons=show_camera_buttons,
        show_list_button=prefs.settings.show_list_button,
        show_add_button=prefs.settings.show_add_button,
        show_filter_button=show_filter_button,
        master_alpha=prefs.settings.master_alpha,
        collection_bar_h=collection_bar_h,
        collection_card_gap=collection_card_gap,
        row_gap=row_gap,
        row_pitch=row_pitch,
        tile_offsets=tile_offsets,
        tile_widths=tile_widths,
        single_collection=single_collection,
        collection_bar_text=prefs.settings.display_mode != "DOTS",
    )


def _get_scrollbar_layout(layout: GridLayout) -> ScrollbarLayout | None:
    if not layout.show_camera_buttons or layout.total_rows <= layout.effective_max_rows:
        return None

    sb_w = SCROLLBAR_WIDTH * layout.scale
    track_right = layout.origin_x + layout.grid_width + sb_w + 1 * layout.scale
    track_h = layout.height_for_rows(layout.effective_max_rows)
    track_bottom = layout.origin_y + layout.grid_offset_y

    visible_rows = layout.effective_max_rows
    thumb_ratio = visible_rows / layout.total_rows
    thumb_h = max(track_h * thumb_ratio, SCROLLBAR_MIN_THUMB * layout.scale)
    scroll_max_px = layout.scroll_max_px

    thumb_t = 1.0 - layout.scroll_px / scroll_max_px if scroll_max_px > 0 else 0.0
    thumb_y = track_bottom + (track_h - thumb_h) * thumb_t

    hit_width = 12 * layout.scale
    hit_right = track_right + 2 * layout.scale
    hit_left = hit_right - hit_width
    return ScrollbarLayout(
        track_right=track_right,
        track_bottom=track_bottom,
        track_top=track_bottom + track_h,
        track_h=track_h,
        thumb_y=thumb_y,
        thumb_h=thumb_h,
        hit_left=hit_left,
        hit_right=hit_right,
        scroll_max_px=scroll_max_px,
    )


# ------------------------------------------------------------------------
#    Hit-Testing
# ------------------------------------------------------------------------


def _get_tile_at_mouse(layout: GridLayout, mouse_x: float, mouse_y: float) -> int | None:
    content_bottom = layout.content_bottom
    content_top = layout.content_top
    for i in range(layout.start_index, layout.end_index):
        box_x = layout.origin_x + layout.tile_offsets[i - layout.start_index]
        # Clamp to the content area so a half-scrolled row only responds in its
        # visible part.
        box_y = max(layout.row_bottom_y(i // layout.columns), content_bottom)
        box_top = min(box_y + layout.th, content_top)

        if box_x <= mouse_x <= box_x + layout.tile_width(i) and box_y <= mouse_y <= box_top:
            return i
    return None


def _is_mouse_in_grid(layout: GridLayout, mouse_x: float, mouse_y: float) -> bool:
    grid_left = layout.origin_x - layout.gap
    grid_right = layout.origin_x + layout.grid_width + layout.gap
    grid_bottom = layout.origin_y - layout.row_gap
    grid_top = layout.origin_y + layout.grid_offset_y + layout.height_for_rows(layout.visible_rows)

    if sb := _get_scrollbar_layout(layout):
        grid_right = max(grid_right, sb.hit_right)

    return grid_left <= mouse_x <= grid_right and grid_bottom <= mouse_y <= grid_top


def _plus_button_width(scale: float, total_cameras: int, font_size: int) -> float:
    """Return the add button width; an empty grid carries a text label."""
    if total_cameras >= 1:
        return PLUS_BUTTON_SIZE * scale
    blf.size(FONT_ID, font_size)
    text_w = blf.dimensions(FONT_ID, ADD_BUTTON_LABEL)[0]
    return ICON_SIZE * scale + LABEL_ICON_GAP * scale + text_w + 2 * LABEL_PADDING * scale


def _is_button_column(show_list_button: bool, show_add_button: bool, grid_height: float, scale: float) -> bool:
    """Return True when both action buttons should stack vertically.

    Stacking only fits when the drawn grid block is at least as tall as the
    two buttons plus their gap, so a single tall thumbnail row stacks while
    a single tile row, or a short run of dot rows, stays in a row.
    """
    return show_list_button and show_add_button and grid_height >= (2 * PLUS_BUTTON_SIZE + PLUS_BUTTON_GAP) * scale


def _get_button_rects(
    layout: GridLayout,
) -> tuple[tuple[float, float, float, float] | None, tuple[float, float, float, float] | None]:
    """Return the (list button, plus button) rects, or (None, None) when they don't fit.

    The buttons sit on the right of the grid (or scrollbar). When the grid
    block is tall enough for both buttons stacked and both buttons are shown,
    they stack in a column with the add button on top; otherwise they form
    a row with the list button left of the plus button. An empty grid drops the
    row centers cleanly inside its panel. Sizing reserves space and
    RIGHT/CENTER shift the grid left, so the buttons never flip or hide.
    """
    if not layout.show_list_button and not layout.show_add_button:
        return None, None
    height = PLUS_BUTTON_SIZE * layout.scale
    gap = PLUS_BUTTON_GAP * layout.scale
    side_padding = (HORIZONTAL_PADDING * layout.scale) / 2.0
    right_limit = layout.region.width - layout.right_overlap - side_padding

    if sb := _get_scrollbar_layout(layout):
        base_x = sb.hit_right + gap
    elif layout.total_cameras < 1 or not layout.show_camera_buttons:
        base_x = layout.origin_x
    else:
        base_x = layout.origin_x + layout.grid_width + gap

    plus_width = (
        _plus_button_width(layout.scale, layout.total_cameras, layout.font_size) if layout.show_add_button else height
    )
    rects: list[tuple[float, float, float, float]] = []
    # Center on the grid block so the buttons share its vertical center.
    grid_height = layout.height_for_rows(layout.visible_rows)
    if _is_button_column(layout.show_list_button, layout.show_add_button, grid_height, layout.scale):
        y = layout.origin_y + layout.grid_offset_y + (grid_height - (2 * height + gap)) / 2.0
        if layout.show_list_button:
            rects.append((round(base_x), round(y), height, height))
        if layout.show_add_button:
            rects.append((round(base_x), round(y + height + gap), plus_width, height))
    else:
        y = layout.origin_y + layout.grid_offset_y + (grid_height - height) / 2.0
        x = base_x
        if layout.show_list_button:
            rects.append((round(x), round(y), height, height))
            x += height + gap
        if layout.show_add_button:
            rects.append((round(x), round(y), plus_width, height))
    if not rects or max(rect[0] + rect[2] for rect in rects) > right_limit:
        return None, None
    list_rect = rects[0] if layout.show_list_button else None
    plus_rect = rects[-1] if layout.show_add_button else None
    return list_rect, plus_rect


def _get_plus_button_rect(layout: GridLayout) -> tuple[float, float, float, float] | None:
    """Return (x, y, w, h) of the plus button, or None if it doesn't fit."""
    return _get_button_rects(layout)[1]


def _get_list_button_rect(layout: GridLayout) -> tuple[float, float, float, float] | None:
    """Return (x, y, w, h) of the camera list button, or None if it doesn't fit."""
    return _get_button_rects(layout)[0]


def _get_filter_button_rect(layout: GridLayout) -> tuple[float, float, float, float] | None:
    """Return (x, y, w, h) of the filter button, or None when it is hidden.

    The button anchors before the switcher, left of the grid block, and shares
    the block's vertical center with the action buttons.
    """
    if not layout.show_filter_button:
        return None
    height = PLUS_BUTTON_SIZE * layout.scale
    gap = PLUS_BUTTON_GAP * layout.scale
    width = _filter_button_width(layout.scale)
    grid_height = layout.height_for_rows(layout.visible_rows)
    x = layout.origin_x - gap - width
    y = layout.origin_y + layout.grid_offset_y + (grid_height - height) / 2.0
    return (round(x), round(y), width, height)


def _filter_button_width(scale: float) -> float:
    """Return the filter button width: the button square plus the arrow tail slot.

    The glyph centers inside the button square and the arrow sits flush
    against it, so only the button's right edge keeps its padding, like the
    icon menu buttons in the Node Marks overlay.
    """
    chevron = ICON_SIZE * scale / ARROW_CANVAS_RATIO
    return PLUS_BUTTON_SIZE * scale + FILTER_ARROW_PADDING * scale + chevron


def _is_mouse_in_plus_button(layout: GridLayout, mx: float, my: float) -> bool:
    """Return True if the mouse is over the plus button."""
    rect = _get_plus_button_rect(layout)
    if rect is None:
        return False
    x, y, w, h = rect
    return x <= mx <= x + w and y <= my <= y + h


def _is_mouse_in_list_button(layout: GridLayout, mx: float, my: float) -> bool:
    """Return True if the mouse is over the camera list button."""
    rect = _get_list_button_rect(layout)
    if rect is None:
        return False
    x, y, w, h = rect
    return x <= mx <= x + w and y <= my <= y + h


def _is_mouse_in_filter_button(layout: GridLayout, mx: float, my: float) -> bool:
    """Return True if the mouse is over the filter button."""
    rect = _get_filter_button_rect(layout)
    if rect is None:
        return False
    x, y, w, h = rect
    return x <= mx <= x + w and y <= my <= y + h
