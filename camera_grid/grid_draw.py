"""Camera grid viewport drawing routines and draw handler."""

import math
import time

import blf
import bpy

from .gpu_draw import (
    _draw_filled_rounded_rect,
    _draw_pill,
    _draw_rounded_rect_border,
    _draw_text_with_outline,
    _draw_text_with_shadow,
    _draw_texture_2d_with_alpha,
    _get_theme_colors,
    _resolve_text_shadow,
)
from .grid_layout import (
    ADD_BUTTON_LABEL,
    ARROW_CANVAS_RATIO,
    BADGE_FONT_ID,
    COLLECTION_FONT_SIZE,
    COLLECTION_ICON_GAP,
    FILTER_ARROW_PADDING,
    FONT_ID,
    FONT_SIZE,
    HORIZONTAL_PADDING,
    ICON_SIZE,
    INFO_TEXT_TOP_GAP,
    LABEL_ICON_GAP,
    LABEL_TEXT_PADDING,
    PANEL_PADDING,
    SCROLLBAR_WIDTH,
    SCROLLBAR_WIDTH_HOVER,
    SHADOW_OFFSET,
    GridLayout,
    _camera_collection_name,
    _compute_grid_layout,
    _get_filter_button_rect,
    _get_list_button_rect,
    _get_plus_button_rect,
    _get_scrollbar_layout,
    _has_info_content,
)
from .grid_preview import (
    ThumbnailManager,
    _evict_orphaned_thumbnails,
    _get_camera_state_signature,
    _queue_missing_thumbnails,
)
from .grid_state import GridState, _ensure_area_states
from .helpers import _alpha_mul, _camera_anim_flags, _compute_outline_color, _edge_center, _rgba
from .icons import _draw_icon


def _panel_horizontal_bounds(layout: GridLayout) -> tuple[float, float]:
    """Return the panel's (left, right) edges, wrapping the buttons."""
    bg_margin = PANEL_PADDING * layout.scale
    g_left = layout.origin_x - bg_margin
    g_right = layout.origin_x + layout.grid_width + bg_margin
    for rect in (_get_filter_button_rect(layout), _get_list_button_rect(layout), _get_plus_button_rect(layout)):
        if rect:
            bx, _, bw, _ = rect
            g_left = min(g_left, bx - bg_margin)
            g_right = max(g_right, bx + bw + bg_margin)
    return g_left, g_right


def _panel_top_y(layout: GridLayout) -> float:
    """Return the panel's top edge, wrapping the buttons."""
    bg_margin = PANEL_PADDING * layout.scale
    g_top = layout.origin_y + layout.grid_offset_y + layout.height_for_rows(layout.visible_rows) + bg_margin
    for rect in (_get_filter_button_rect(layout), _get_list_button_rect(layout), _get_plus_button_rect(layout)):
        if rect:
            _, by, _, bh = rect
            g_top = max(g_top, by + bh + bg_margin)
    return g_top


def _draw_background_panel(layout: GridLayout, colors: dict):
    if not layout.show_camera_buttons and not (
        _get_filter_button_rect(layout) or _get_list_button_rect(layout) or _get_plus_button_rect(layout)
    ):
        return
    bg_margin = PANEL_PADDING * layout.scale
    g_left, g_right = _panel_horizontal_bounds(layout)
    g_bottom = layout.origin_y - bg_margin
    g_top = _panel_top_y(layout)

    radius = layout.panel_radius * 1
    shadow_offset = SHADOW_OFFSET * layout.scale

    _draw_filled_rounded_rect(
        g_left + 1,
        g_bottom - shadow_offset,
        g_right - g_left - 1,
        g_top - g_bottom,
        radius,
        _alpha_mul((0.0, 0.0, 0.0, 0.4), layout.master_alpha),
    )

    _draw_filled_rounded_rect(g_left, g_bottom, g_right - g_left, g_top - g_bottom, radius, colors["bg_color"])

    _draw_rounded_rect_border(
        g_left,
        g_bottom,
        g_right - g_left,
        g_top - g_bottom,
        radius,
        colors["panel_border"],
        0.5 * layout.scale,
    )


def _draw_dot_tiles(layout: GridLayout, colors: dict):
    """Draw camera tiles in DOTS mode — rounded rects with no text labels."""
    shadow_offset = SHADOW_OFFSET * layout.scale
    line_width = 0.15 * layout.scale

    for i in range(layout.start_index, layout.end_index):
        cam = layout.cameras[i]
        x = round(layout.origin_x + layout.tile_offsets[i - layout.start_index])
        y = round(
            layout.origin_y + layout.grid_offset_y + layout.tile_bottom_offset((i // layout.columns) - layout.start_row)
        )

        if y > layout.region.height or y + layout.th < 0:
            continue

        selected = cam.select_get()
        is_active = cam == layout.active_camera
        is_active_obj = cam == layout.active_object
        is_hovered = i == layout.hovered_tile

        if is_active:
            base_col = colors["tile_picked"]
        else:
            base_col = colors["tile_default"]

        radius = layout.radius
        # Draw the background shadow
        _draw_filled_rounded_rect(
            x,
            y - shadow_offset,
            layout.tw,
            layout.th,
            radius,
            _alpha_mul((0.0, 0.0, 0.0, 0.4), layout.master_alpha),
        )

        # Draw the tile background
        _draw_filled_rounded_rect(x, y, layout.tw, layout.th, radius, base_col)

        # Draw the tile highlight (if hovered)
        if is_hovered:
            _draw_filled_rounded_rect(
                x, y, layout.tw, layout.th, radius, _rgba(colors["text"], 0.04 * layout.master_alpha)
            )

        _draw_rounded_rect_border(x, y, layout.tw, layout.th, radius, colors["tile_border"], line_width)

        if selected:
            _draw_rounded_rect_border(
                x,
                y,
                layout.tw,
                layout.th,
                radius,
                colors["border_active"] if is_active_obj else colors["border_selected"],
                line_width,
            )


def _draw_label_tiles(layout: GridLayout, colors: dict, prefs):
    """Draw camera tiles in TILES mode — rounded rects with centered text labels."""
    font_id = FONT_ID
    blf.size(font_id, layout.font_size)
    _, ref_font_h = blf.dimensions(font_id, "Ag")

    shadow_offset = SHADOW_OFFSET * layout.scale
    line_width = 0.5 * layout.scale
    ellipsis_width = blf.dimensions(font_id, "...")[0]
    inset = line_width * 2
    icon_size = ICON_SIZE * layout.scale
    icon_pad = 5 * layout.scale
    radius = layout.radius

    for i in range(layout.start_index, layout.end_index):
        cam = layout.cameras[i]
        tile_w = layout.tile_width(i)
        max_t_w = tile_w - LABEL_TEXT_PADDING * layout.scale
        x = layout.origin_x + layout.tile_offsets[i - layout.start_index]
        y = layout.origin_y + layout.grid_offset_y + layout.tile_bottom_offset((i // layout.columns) - layout.start_row)

        if y > layout.region.height or y + layout.th < 0:
            continue

        selected = cam.select_get()
        is_active = cam == layout.active_camera
        is_active_obj = cam == layout.active_object
        is_hovered = i == layout.hovered_tile

        if is_active:
            base_col = colors["tile_picked"]
        else:
            base_col = colors["tile_default"]

        # Draw the background shadow
        _draw_filled_rounded_rect(
            x, y - shadow_offset, tile_w, layout.th, radius, _alpha_mul((0.0, 0.0, 0.0, 0.4), layout.master_alpha)
        )

        # Draw the tile background
        _draw_filled_rounded_rect(x, y, tile_w, layout.th, radius * 1.25, base_col)

        # Draw the tile highlight (if hovered)
        if is_hovered:
            _draw_filled_rounded_rect(
                x, y, tile_w, layout.th, radius, _rgba(colors["text"], 0.04 * layout.master_alpha)
            )

        _draw_rounded_rect_border(x, y, tile_w, layout.th, radius, colors["tile_border"], line_width * 0.5)

        # Draw the tile border (if selected or active)
        if selected:
            border_col = colors["border_active"] if is_active_obj else colors["border_selected"]
            _draw_rounded_rect_border(x, y, tile_w, layout.th, radius, border_col, line_width)

            if selected and is_active:
                if tile_w - 2 * inset > 0 and layout.th - 2 * inset > 0:
                    _draw_rounded_rect_border(
                        x + inset,
                        y + inset,
                        tile_w - 2 * inset,
                        layout.th - 2 * inset,
                        max(0.0, layout.radius - inset),
                        colors["tile_picked"],
                        line_width,
                    )

        anim_flags = _camera_anim_flags(cam) if prefs.settings.show_status_icons else (False, False)
        icon_count = int(anim_flags[0]) + int(anim_flags[1])
        icon_w = icon_count * (icon_size + icon_pad)
        if icon_count and tile_w <= icon_w + 19 * layout.scale:
            anim_flags = (False, False)
            icon_w = 0.0
        avail_w = max_t_w - icon_w
        text = cam.name
        if blf.dimensions(font_id, text)[0] > avail_w:
            max_w_no_ell = max(1.0, avail_w - ellipsis_width)
            left, right = len(text) // 2, len(text) // 2 + 1
            while (
                left > 0 and right < len(text) and blf.dimensions(font_id, text[:left] + text[right:])[0] > max_w_no_ell
            ):
                left -= 1
                right += 1
            text = text[:left] + "..." + text[right:]

        text_w, _ = blf.dimensions(font_id, text)
        if selected:
            text_color = colors["border_active"] if is_active_obj else colors["border_selected"]
        elif is_active:
            text_color = colors["tile_text"]
        else:
            text_color = colors["tile_text_inactive"]
        text_shadow_type, text_shadow_color, text_shadow_offset = _resolve_text_shadow(text_color, layout.scale)
        _draw_text_with_shadow(
            font_id,
            text,
            x + (tile_w - icon_w - text_w) / 2,
            y + (layout.th - ref_font_h) / 2 + 1,
            text_color,
            layout.scale,
            shadow_type=text_shadow_type,
            shadow_color=text_shadow_color,
            shadow_offset=text_shadow_offset,
        )
        icon_x = x + tile_w - icon_w
        if anim_flags[0]:
            _draw_icon(
                "anim_data",
                icon_x,
                y + (layout.th - icon_size) / 2,
                icon_size,
                layout.master_alpha,
                color=text_color,
            )
            icon_x += icon_size + icon_pad
        if anim_flags[1]:
            _draw_icon(
                "constraint",
                icon_x,
                y + (layout.th - icon_size) / 2,
                icon_size,
                layout.master_alpha,
                color=text_color,
            )


def _draw_thumbnail_tiles(layout: GridLayout, colors: dict, prefs, active_scene):
    """Draw camera tiles in THUMBNAILS mode — cached preview images with badge labels."""
    font_id = FONT_ID
    blf.size(font_id, layout.font_size)

    line_width = 0.5 * layout.scale
    radius = 0
    ellipsis_width = blf.dimensions(font_id, "...")[0]
    badge_pad = 3 * layout.scale
    max_t_w = layout.tw - badge_pad * 2
    badge_font_size = max(6, int(FONT_SIZE * layout.scale))
    shadow_offset = SHADOW_OFFSET * layout.scale

    blf.size(BADGE_FONT_ID, badge_font_size)

    for i in range(layout.start_index, layout.end_index):
        cam = layout.cameras[i]
        x = layout.origin_x + layout.tile_offsets[i - layout.start_index]
        y = layout.origin_y + layout.grid_offset_y + layout.tile_bottom_offset((i // layout.columns) - layout.start_row)

        if y > layout.region.height or y + layout.th < 0:
            continue

        selected = cam.select_get()
        is_active = cam == layout.active_camera
        is_active_obj = cam == layout.active_object
        is_hovered = i == layout.hovered_tile

        cached = ThumbnailManager.cache.get(cam.name)
        is_valid, is_stale = False, False
        if cached:
            sig = _get_camera_state_signature(cam, active_scene)
            if cached[0] == ThumbnailManager.gen and cached[2] == sig:
                is_valid = True
            elif cached[0] == ThumbnailManager.gen:
                is_stale = True

        if is_valid:
            ThumbnailManager.cache[cam.name] = (
                cached[0],
                cached[1],
                cached[2],
                time.monotonic(),
            )
            ThumbnailManager.stale.discard(cam.name)
        elif is_stale:
            ThumbnailManager.stale.add(cam.name)

        # Tile Shadow
        _draw_filled_rounded_rect(
            x, y - shadow_offset, layout.tw, layout.th, radius, _alpha_mul((0.0, 0.0, 0.0, 0.4), layout.master_alpha)
        )

        # Tile Background
        _draw_filled_rounded_rect(x, y, layout.tw, layout.th, radius, colors["tile_default"])

        # Draw Tile Texture
        if cached:
            _draw_texture_2d_with_alpha(
                cached[1].texture_color, x, y, layout.tw, layout.th, layout.master_alpha, srgb=True
            )

        # Stale Tile Overlay
        if not is_valid and is_stale:
            _draw_filled_rounded_rect(
                x, y, layout.tw, layout.th, radius, _rgba(colors["tile_default"], 0.5 * layout.master_alpha)
            )

        # Active Tile Overlay
        if is_active:
            _draw_filled_rounded_rect(
                x, y, layout.tw, layout.th, radius, _rgba(colors["tile_picked"], 0.15 * layout.master_alpha)
            )

        # Hovered Tile Overlay
        if is_hovered:
            _draw_filled_rounded_rect(
                x, y, layout.tw, layout.th, radius, _rgba(colors["text"], 0.02 * layout.master_alpha)
            )

        # Animated Camera Markers
        anim_flags = _camera_anim_flags(cam) if prefs.settings.show_status_icons else (False, False)
        if any(anim_flags):
            glyph = ICON_SIZE * layout.scale
            gpad = 4 * layout.scale
            if anim_flags[1]:
                _draw_icon(
                    "constraint",
                    x + layout.tw - glyph - gpad,
                    y + layout.th - glyph - gpad,
                    glyph,
                    layout.master_alpha,
                    color=colors["info_text"],
                )
            if anim_flags[0]:
                offset = glyph + gpad * 2 if anim_flags[1] else 0.0
                _draw_icon(
                    "anim_data",
                    x + layout.tw - glyph - gpad - offset,
                    y + layout.th - glyph - gpad,
                    glyph,
                    layout.master_alpha,
                    color=colors["info_text"],
                )

        # Draw Light Tile Border
        _draw_rounded_rect_border(x, y, layout.tw, layout.th, radius, colors["tile_border"], line_width)

        # Selected Tile Border
        if selected or is_active:
            if selected and is_active:
                _draw_rounded_rect_border(
                    x,
                    y,
                    layout.tw,
                    layout.th,
                    radius,
                    colors["tile_picked"],
                    line_width * 2,
                )

            border_col = (
                (colors["border_active"] if is_active_obj else colors["border_selected"])
                if selected
                else colors["tile_picked"]
            )
            _draw_rounded_rect_border(x, y, layout.tw, layout.th, radius, border_col, line_width)

        # Tile Camera Name
        if prefs.settings.show_preview_names:
            text = cam.name
            if blf.dimensions(font_id, text)[0] > max_t_w:
                max_w_no_ell = max_t_w - ellipsis_width
                left, right = len(text) // 2, len(text) // 2 + 1
                while (
                    left > 0
                    and right < len(text)
                    and blf.dimensions(font_id, text[:left] + text[right:])[0] > max_w_no_ell
                ):
                    left -= 1
                    right += 1
                text = text[:left] + "..." + text[right:]

            btw, bth = (blf.dimensions(BADGE_FONT_ID, text)[0], 8 * layout.scale)
            bw, _ = btw + badge_pad * 2, bth + badge_pad * 2
            bx, by = x + round((layout.tw - bw) / 2), y + badge_pad

            # bg_col = colors["tile_picked"] if is_active else colors["tile_default"]
            # _draw_filled_rounded_rect(bx, by, bw, bh, badge_pad, _rgba(bg_col, 0.5 * layout.master_alpha))

            _draw_text_with_outline(
                BADGE_FONT_ID,
                text,
                bx + badge_pad,
                by + badge_pad,
                colors["info_text"],
                base_color=colors["info_text"],
            )


def _draw_button_chrome(
    x: float, y: float, w: float, h: float, radius: float, fill, scale: float, alpha: float, border_color
) -> None:
    """Draw a grid button's shadow, fill inset inside its outline border, and border."""
    line_width = 0.5 * scale
    inset = line_width
    _draw_filled_rounded_rect(x, y - SHADOW_OFFSET * scale, w, h, radius, _alpha_mul((0.0, 0.0, 0.0, 0.4), alpha))
    _draw_filled_rounded_rect(x + inset, y + inset, w - 2 * inset, h - 2 * inset, max(0.0, radius - inset), fill)
    _draw_rounded_rect_border(x, y, w, h, radius, border_color, line_width)


def _draw_plus_button(layout: GridLayout, colors: dict):
    """Draw the plus button for adding a new camera from the current view."""
    rect = _get_plus_button_rect(layout)
    if rect is None:
        return

    x, y, w, h = rect
    radius = layout.radius

    # Node-marks style interaction: brighten the fill while hovered.
    base = colors["tile_default"]
    if layout.plus_button_pressed:
        fill = colors["tile_picked"]
        icon_color = colors["tile_text"]
    else:
        icon_color = colors["tile_text_inactive"]
        if layout.plus_button_hovered:
            fill = (base[0] * 1.15, base[1] * 1.15, base[2] * 1.15, base[3])
        else:
            fill = base

    _draw_button_chrome(x, y, w, h, radius, fill, layout.scale, layout.master_alpha, colors["tile_border"])

    icon_size = round(ICON_SIZE * layout.scale)
    if layout.total_cameras < 1:
        # Empty grid: pair the icon with a text label, centered in the button.
        blf.size(FONT_ID, layout.font_size)
        text_w, _ = blf.dimensions(FONT_ID, ADD_BUTTON_LABEL)
        _, ref_h = blf.dimensions(FONT_ID, "Ag")
        content_w = icon_size + LABEL_ICON_GAP * layout.scale + text_w
        cx = x + (w - content_w) / 2.0
        _draw_icon("add", cx, y + (h - icon_size) / 2.0, icon_size, layout.master_alpha, color=icon_color)
        _draw_text_with_shadow(
            FONT_ID,
            ADD_BUTTON_LABEL,
            cx + icon_size + LABEL_ICON_GAP * layout.scale,
            y + (h - ref_h) / 2.0 + 1,
            icon_color,
            layout.scale,
        )
    else:
        # Small add icon centered in the button.
        _draw_icon(
            "add",
            x + (w - icon_size) / 2,
            y + (h - icon_size) / 2,
            icon_size,
            layout.master_alpha,
            color=icon_color,
        )


def _draw_list_button(layout: GridLayout, colors: dict):
    """Draw the camera list button that opens the camera menu."""
    rect = _get_list_button_rect(layout)
    if rect is None:
        return

    x, y, w, h = rect
    radius = layout.radius

    # Menu palette, like NodeMap's menu buttons: brighten the fill while hovered.
    base = colors["menu_default"]
    if layout.list_button_pressed:
        fill = colors["menu_picked"]
        icon_color = colors["menu_text_selected"]
    else:
        icon_color = colors["menu_text"]
        if layout.list_button_hovered:
            fill = (base[0] * 1.15, base[1] * 1.15, base[2] * 1.15, base[3])
        else:
            fill = base

    _draw_button_chrome(x, y, w, h, radius, fill, layout.scale, layout.master_alpha, colors["menu_border"])

    # Draw the canvas at the standard icon size, like the add icon: the
    # chevron fills only half the canvas width, so it renders at the same
    # scale as the other overlay icons.
    icon_size = round(ICON_SIZE * layout.scale)
    _draw_icon(
        "downarrow",
        x + (w - icon_size) / 2,
        y + (h - icon_size) / 2,
        icon_size,
        layout.master_alpha,
        color=icon_color,
    )


def _draw_filter_button(layout: GridLayout, colors: dict):
    """Draw the filter button that opens the camera filter menu."""
    rect = _get_filter_button_rect(layout)
    if rect is None:
        return

    x, y, w, h = rect
    radius = layout.radius

    # Menu palette, like the list button: brighten the fill while hovered.
    base = colors["menu_default"]
    if layout.filter_button_pressed:
        fill = colors["menu_picked"]
        icon_color = colors["menu_text_selected"]
    else:
        icon_color = colors["menu_text"]
        if layout.filter_button_hovered:
            fill = (base[0] * 1.15, base[1] * 1.15, base[2] * 1.15, base[3])
        else:
            fill = base

    _draw_button_chrome(x, y, w, h, radius, fill, layout.scale, layout.master_alpha, colors["menu_border"])

    # Node-marks style menu button: the glyph keeps its square at the left
    # while the down arrow sits flush against it at the right edge.
    icon_size = round(ICON_SIZE * layout.scale)
    chevron_w = max(1, round(icon_size / ARROW_CANVAS_RATIO))
    padding = max(1, round(FILTER_ARROW_PADDING * layout.scale))
    square_w = w - padding - chevron_w
    _draw_icon(
        "filter",
        x + (square_w - icon_size) / 2,
        y + (h - icon_size) / 2,
        icon_size,
        layout.master_alpha,
        color=icon_color,
    )
    center_x = x + w - padding - chevron_w / 2
    center_y = y + h / 2
    _draw_icon(
        "downarrow",
        center_x - icon_size / 2,
        center_y - icon_size / 2,
        icon_size,
        layout.master_alpha,
        color=icon_color,
    )


def _truncate_text_end(font_id: int, text: str, max_width: float) -> str:
    """Return *text* shortened with an end ellipsis to fit *max_width*."""
    if blf.dimensions(font_id, text)[0] <= max_width:
        return text
    ellipsis = "..."
    if blf.dimensions(font_id, ellipsis)[0] > max_width:
        return ""
    while text and blf.dimensions(font_id, text + ellipsis)[0] > max_width:
        text = text[:-1]
    return text + ellipsis


def _collection_runs(layout: GridLayout) -> list[tuple[int, int, str]]:
    """Return runs of visible tiles sharing a collection within each row.

    When every camera shares one collection, return a single run spanning
    all visible tiles so one card is drawn under the bottom row.
    """
    runs: list[tuple[int, int, str]] = []
    if layout.end_index <= layout.start_index:
        return runs
    if layout.single_collection:
        name = _camera_collection_name(layout.cameras[layout.start_index])
        return [(layout.start_index, layout.end_index - 1, name)] if name else runs
    run_start = layout.start_index
    run_name = _camera_collection_name(layout.cameras[run_start])
    for i in range(layout.start_index + 1, layout.end_index + 1):
        name = _camera_collection_name(layout.cameras[i]) if i < layout.end_index else None
        if i >= layout.end_index or i % layout.columns == 0 or name != run_name:
            runs.append((run_start, i - 1, run_name))
            if i < layout.end_index:
                run_start = i
                run_name = name if name is not None else ""
    return runs


def _first_collection_tag(cam: bpy.types.Object) -> str:
    """Return the color tag of the first collection containing *cam*, or "NONE"."""
    try:
        collections = cam.users_collection
        return collections[0].color_tag if collections else "NONE"
    except (AttributeError, ReferenceError):
        return "NONE"


def _draw_collection_cards(layout: GridLayout, colors: dict):
    """Draw a card under each run of same-collection tiles, tinted by the collection color.

    A single collection spanning all cameras draws one card under the bottom row.
    """
    bar_h = layout.collection_bar_h
    if bar_h <= 0:
        return
    font_id = FONT_ID
    blf.size(font_id, max(6, int(COLLECTION_FONT_SIZE * layout.scale)))
    _, ref_h = blf.dimensions(font_id, "Ag")
    base = colors["tile_default"]
    neutral_color = (
        base[0] + (1.0 - base[0]) * 0.3,
        base[1] + (1.0 - base[1]) * 0.3,
        base[2] + (1.0 - base[2]) * 0.3,
        base[3],
    )
    try:
        theme_colors = [tuple(entry.color) for entry in bpy.context.preferences.themes[0].collection_color]
    except (AttributeError, IndexError, ReferenceError):
        theme_colors = []
    radius = max(1.0, layout.radius)
    pad = 4 * layout.scale
    icon_size = max(1, round(ICON_SIZE / 2 * layout.scale))
    icon_gap = max(1, round(COLLECTION_ICON_GAP * layout.scale))
    for first_i, last_i, name in _collection_runs(layout):
        if not name:
            continue
        if layout.single_collection:
            first_x = layout.origin_x
            card_w = layout.grid_width
        else:
            first_offset = layout.tile_offsets[first_i - layout.start_index]
            first_x = layout.origin_x + first_offset
            card_w = layout.tile_offsets[last_i - layout.start_index] - first_offset + layout.tile_width(last_i)
        tile_y = (
            layout.origin_y
            + layout.grid_offset_y
            + layout.tile_bottom_offset((last_i // layout.columns) - layout.start_row)
        )
        card_y = tile_y - layout.collection_card_gap - bar_h
        card_color = neutral_color
        tag = _first_collection_tag(layout.cameras[first_i])
        if tag.startswith("COLOR_"):
            try:
                tag_index = int(tag[6:]) - 1
            except ValueError:
                tag_index = -1
            if 0 <= tag_index < len(theme_colors):
                rgb = theme_colors[tag_index]
                card_color = _alpha_mul((rgb[0], rgb[1], rgb[2], 1.0), layout.master_alpha)
        text_color = _rgba(_compute_outline_color((card_color[0], card_color[1], card_color[2], 1.0)), 1.0)

        _draw_filled_rounded_rect(first_x, card_y, card_w, bar_h, radius, card_color)
        _draw_rounded_rect_border(
            first_x, card_y, card_w, bar_h, radius, _alpha_mul(colors["tile_border"], 0.6), 0.5 * layout.scale
        )
        text = _truncate_text_end(font_id, name, max(0.0, card_w - 2 * pad - icon_size - icon_gap))
        if not text:
            continue
        text_w, _ = blf.dimensions(font_id, text)
        content_w = icon_size + icon_gap + text_w
        content_x = first_x + (card_w - content_w) / 2
        _draw_icon(
            "group",
            round(content_x),
            round(card_y + (bar_h - icon_size) / 2),
            icon_size,
            layout.master_alpha,
            color=text_color,
        )
        shadow_type, shadow_color, shadow_offset = _resolve_text_shadow(text_color, layout.scale)
        _draw_text_with_shadow(
            font_id,
            text,
            content_x + icon_size + icon_gap,
            card_y + (bar_h - ref_h) / 2 + 1,
            text_color,
            layout.scale,
            shadow_type=shadow_type,
            shadow_color=_alpha_mul(shadow_color, layout.master_alpha),
            shadow_offset=shadow_offset,
        )


def _draw_camera_tiles(layout: GridLayout, colors: dict, prefs, active_scene):
    """Dispatch to the appropriate display-type draw function."""
    if not layout.show_camera_buttons:
        return
    display_mode = prefs.settings.display_mode
    if display_mode == "THUMBNAILS":
        _draw_thumbnail_tiles(layout, colors, prefs, active_scene)
    elif display_mode == "TILES":
        _draw_label_tiles(layout, colors, prefs)
    else:  # DOTS
        _draw_dot_tiles(layout, colors)
    _draw_collection_cards(layout, colors)


def _draw_scrollbar(layout: GridLayout, colors: dict):
    if layout.total_rows <= layout.effective_max_rows:
        return
    if sb := _get_scrollbar_layout(layout):
        is_hovered = layout.scrollbar_hovered
        bar_right = sb.track_right
        bar_width = (SCROLLBAR_WIDTH_HOVER if is_hovered else SCROLLBAR_WIDTH) * layout.scale
        bar_left = bar_right - bar_width

        inner = colors["scroll_inner"]
        track_alpha = (min(inner[3], 0.15) if not is_hovered else max(inner[3], 0.15)) * layout.master_alpha
        fill_color = _rgba(inner, track_alpha)
        _draw_filled_rounded_rect(
            round(bar_left),
            round(sb.track_bottom),
            round(bar_right - bar_left),
            round(sb.track_h),
            bar_width / 2.0,
            fill_color,
        )

        alpha = 1.0 if is_hovered else 0.6
        color = _rgba(colors["scroll_bar"], alpha * layout.master_alpha)
        _draw_pill(
            round(bar_left),
            round(sb.thumb_y),
            round(bar_right - bar_left),
            round(sb.thumb_h),
            color,
        )


def _draw_footer_info(layout: GridLayout, colors: dict):
    font_id = FONT_ID
    blf.size(font_id, layout.font_size)
    prefs = bpy.context.preferences.addons.get(__package__).preferences
    parts = []

    if active_cam := layout.active_camera:
        data = active_cam.data
        cam_type = getattr(data, "type", "PERSP")

        if prefs.settings.show_active_camera_name:
            parts.append(active_cam.name)

        if prefs.settings.show_camera_type:
            type_labels = {"PERSP": "Perspective", "ORTHO": "Orthographic", "PANO": "Panoramic"}
            parts.append(f"Type: {type_labels.get(cam_type, cam_type)}")

        if cam_type == "PERSP":
            if prefs.settings.show_camera_lens:
                lens = getattr(data, "lens", 0)
                lens_unit = getattr(data, "lens_unit", "MILLIMETERS")
                if lens_unit == "FOV":
                    angle = getattr(data, "angle", 0)
                    if angle > 0:
                        parts.append(f"Lens: {math.degrees(angle):.1f}°")
                elif lens > 0:
                    parts.append(f"Lens: {int(lens)} mm")

        if prefs.settings.show_camera_sensor:
            sensor_w = getattr(data, "sensor_width", 0)
            sensor_h = getattr(data, "sensor_height", 0)
            sensor_fit = getattr(data, "sensor_fit", "AUTO")

            if sensor_fit == "AUTO":
                render = bpy.context.scene.render
                aspect = (
                    (render.resolution_x * render.pixel_aspect_x) / (render.resolution_y * render.pixel_aspect_y)
                    if render.resolution_y > 0
                    else 1.0
                )
                if sensor_w > 0 and sensor_h > 0:
                    if aspect >= 1.0:
                        parts.append(f"Sensor: {sensor_w:g} mm")
                    else:
                        parts.append(f"Sensor: {sensor_h:g} mm")
                elif sensor_w > 0:
                    parts.append(f"Sensor: {sensor_w:g} mm")
            elif sensor_fit == "HORIZONTAL":
                if sensor_w > 0:
                    parts.append(f"Sensor: {sensor_w:g} mm")
            elif sensor_fit == "VERTICAL":
                if sensor_h > 0:
                    parts.append(f"Sensor: {sensor_h:g} mm")

            if prefs.settings.show_camera_depth_of_field:
                dof = getattr(data, "dof", None)
                if dof and getattr(dof, "use_dof", False):
                    fstop = getattr(dof, "aperture_fstop", 0)
                    if fstop > 0:
                        if focus_obj := getattr(dof, "focus_object", None):
                            focus_str = focus_obj.name
                        else:
                            focus_str = f"{getattr(dof, 'focus_distance', 0):g} m"
                        parts.append(f"DoF: f/{fstop:g}, {focus_str}")
        elif cam_type == "ORTHO":
            if prefs.settings.show_camera_lens:
                ortho_scale = getattr(data, "ortho_scale", None)
                if ortho_scale:
                    parts.append(f"Scale: {ortho_scale:.2f}")
        elif cam_type == "PANO":
            if prefs.settings.show_camera_lens:
                lens = getattr(data, "lens", 0)
                lens_unit = getattr(data, "lens_unit", "MILLIMETERS")
                if lens_unit == "FOV":
                    angle = getattr(data, "angle", 0)
                    if angle > 0:
                        parts.append(f"Lens: {math.degrees(angle):.1f}°")
                elif lens > 0:
                    parts.append(f"Lens: {int(lens)} mm")

        if prefs.settings.show_camera_clip:
            clip_start = getattr(data, "clip_start", 0)
            clip_end = getattr(data, "clip_end", 0)
            if clip_start > 0 and clip_end > 0:
                parts.append(f"Clip: {clip_start:g}-{clip_end:g}")

        if prefs.settings.show_camera_collection:
            try:
                collections = [coll.name for coll in getattr(active_cam, "users_collection", [])]
            except (AttributeError, ReferenceError):
                collections = []
            if collections:
                parts.append(f"Collection: {', '.join(collections)}")

    if prefs.settings.show_camera_count:
        n = len(layout.cameras)
        count_str = f"Cameras: {n}"
        if layout.show_camera_buttons and layout.total_rows > layout.effective_max_rows:
            count_str = f"Cameras: {n} ({layout.start_index + 1}/{layout.end_index})"
        parts.append(count_str)

        if sel_count := sum(1 for cam in layout.cameras if cam.select_get()):
            parts.append(f"Selected: {sel_count}")

    if not parts:
        return

    info_text = " | ".join(parts)
    iw, _ = blf.dimensions(font_id, info_text)
    panel_left, panel_right = _panel_horizontal_bounds(layout)

    if layout.grid_alignment == "LEFT":
        ix = panel_left
    elif layout.grid_alignment == "RIGHT":
        ix = panel_right - iw
    else:
        # Center on the panel, shifting only when it would clip a bound: the
        # right edge stops at the sidebar and the left at the viewport edge.
        side_padding = (HORIZONTAL_PADDING * layout.scale) / 2.0
        ix = _edge_center(
            (panel_left + panel_right) / 2.0,
            iw,
            layout.left_overlap + side_padding,
            layout.region.width - layout.right_overlap,
        )

    if layout.footer_on_top:
        iy = _panel_top_y(layout) + INFO_TEXT_TOP_GAP * layout.scale
    else:
        iy = layout.origin_y - layout.info_offset_y

    _draw_text_with_outline(font_id, info_text, ix, iy, colors["info_text"], base_color=colors["info_text"])


def _draw_grid():
    _ensure_area_states()
    if not GridState.areas or not any(s.enabled for s in GridState.areas.values()):
        return

    # Auto-spawn modal operator for any window that lacks one
    if (win := bpy.context.window) and win.as_pointer() not in GridState.window_operators:
        try:
            bpy.ops.camgrid.interactive_grid("INVOKE_DEFAULT")
        except Exception:
            pass

    layout = _compute_grid_layout(bpy.context)
    if not layout:
        return

    try:
        colors = _get_theme_colors()
    except (AttributeError, IndexError, ReferenceError):
        return

    prefs = bpy.context.preferences.addons.get(__package__).preferences
    active_scene = bpy.context.scene

    if layout.master_alpha < 1.0:
        colors = {name: _alpha_mul(color, layout.master_alpha) for name, color in colors.items()}

    _evict_orphaned_thumbnails()
    _queue_missing_thumbnails(layout, prefs, active_scene)

    _draw_background_panel(layout, colors)
    _draw_camera_tiles(layout, colors, prefs, active_scene)
    _draw_scrollbar(layout, colors)
    _draw_filter_button(layout, colors)
    _draw_list_button(layout, colors)
    _draw_plus_button(layout, colors)
    if _has_info_content(prefs):
        _draw_footer_info(layout, colors)
