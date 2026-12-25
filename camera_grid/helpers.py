"""Shared helper utilities."""

import math
from typing import Any, TypeVar

import bpy

# Text Outline / Readability
LUMINANCE_R: float = 0.2126
LUMINANCE_G: float = 0.7152
LUMINANCE_B: float = 0.0722
OUTLINE_ALPHA: float = 0.8
OUTLINE_LUMINANCE_THRESHOLD: float = 0.4
TEXT_BG_DISTANCE: float = 0.5
THEME_BACK_DEFAULT: tuple[float, float, float] = (0.050, 0.050, 0.050)


def redraw_ui(mode: str = "VIEW_3D", area_pointer: int | None = None) -> None:
    """Redraw Blender UI areas."""
    ctx = bpy.context
    if not ctx or not ctx.window_manager:
        return
    for window in ctx.window_manager.windows:
        screen = window.screen
        for area in screen.areas:
            if area_pointer is not None:
                try:
                    if area.as_pointer() != area_pointer:
                        continue
                except ReferenceError:
                    continue
            if mode == "ALL" or area.type == mode:
                area.tag_redraw()


def _edge_center(center: float, size: float, safe_min: float, safe_max: float) -> float:
    """Return the origin of a *size* rect centered on *center*, limited by the safe bounds.

    The rect stays centered and only shifts when it would clip a bound.
    """
    return min(max(center - size / 2.0, safe_min), max(safe_max - size, safe_min))


# TypeVar allows type checkers to know the return type matches the 'default' parameter type
T = TypeVar("T")


def _theme(path: str, default: T) -> T:
    """Accesses dynamic path theme options on standard floats or tuples."""
    prefs = bpy.context.preferences
    if not prefs.themes:
        return default
    value: Any = prefs.themes[0]
    try:
        for part in path.split("."):
            value = getattr(value, part)
        if hasattr(value, "copy"):
            return tuple(value)  # type: ignore
        try:
            return tuple(value)  # type: ignore
        except TypeError:
            return value
    except AttributeError:
        return default


def _srgb_to_linear(c: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """Convert sRGB float color (0-1) to linear color space for GPU rendering."""

    def _conv(ch: float) -> float:
        return ch / 12.92 if ch <= 0.04045 else ((ch + 0.055) / 1.055) ** 2.4

    return (_conv(c[0]), _conv(c[1]), _conv(c[2]), c[3])


def _rgba(value: tuple[float, ...], alpha: float) -> tuple[float, float, float, float]:
    """Convert an RGB/RGBA sequence to a strict 4-element RGBA float tuple."""
    return (float(value[0]), float(value[1]), float(value[2]), float(alpha))


def _alpha_mul(color: tuple[float, ...], alpha: float) -> tuple[float, float, float, float]:
    """Return RGBA with the original alpha multiplied by alpha."""
    return (float(color[0]), float(color[1]), float(color[2]), float(color[3] * alpha))


def _get_ui_scale() -> float:
    """Get the current Blender UI scale."""
    return float(bpy.context.preferences.system.ui_scale)


def _get_asset_shelf_height(area: bpy.types.Area) -> int:
    """Calculate the cumulative height of any active Asset Shelf regions in the given area."""
    shelf_height = 0
    for region in area.regions:
        if "ASSET_SHELF" in region.type:
            shelf_height += region.height
    return shelf_height


HEADER_REGION_TYPES = ("HEADER", "TOOL_HEADER")


def _get_header_heights(area: bpy.types.Area) -> tuple[int, int]:
    """Return (top, bottom) heights of header regions overlapping the WINDOW region."""
    top = bottom = 0
    for region in area.regions:
        if region.type not in HEADER_REGION_TYPES:
            continue
        height = int(region.height)
        if height <= 1:
            continue
        align = getattr(region, "alignment", "")
        if align == "TOP" or (not align and int(region.y) > int(area.y)):
            top += height
        elif align == "BOTTOM" or (not align and int(region.y) <= int(area.y)):
            bottom += height
    return top, bottom


def _get_bottom_header_height(area: bpy.types.Area) -> int:
    """Height of bottom headers that overlap the WINDOW region, or 0."""
    return _get_header_heights(area)[1]


def _get_top_header_height(area: bpy.types.Area) -> int:
    """Height of top headers that overlap the WINDOW region, or 0."""
    return _get_header_heights(area)[0]


def _get_left_right_overlap(area: bpy.types.Area) -> tuple[int, int]:
    """Get widths of left (TOOLS) and right (UI) overlapping regions."""
    left = right = 0
    for region in area.regions:
        if region.type == "TOOLS":
            left = int(region.width)
        elif region.type == "UI":
            right = int(region.width)
    return left, right


def _compute_outline_color(rgb: tuple[float, ...]) -> tuple[float, float, float, float]:
    """Compute an appropriate black or white outline color based on input luminance for contrast."""
    luminance = rgb[0] * LUMINANCE_R + rgb[1] * LUMINANCE_G + rgb[2] * LUMINANCE_B
    alpha = rgb[3] if len(rgb) > 3 else 1.0
    if luminance > OUTLINE_LUMINANCE_THRESHOLD:
        return (0.0, 0.0, 0.0, OUTLINE_ALPHA * alpha)
    return (1.0, 1.0, 1.0, OUTLINE_ALPHA * alpha)


def _rgb3(value: tuple[float, ...]) -> tuple[float, float, float]:
    """Return the first three channels of a color sequence as a strict RGB tuple."""
    return (float(value[0]), float(value[1]), float(value[2]))


def _viewport_background_color() -> tuple[float, float, float]:
    """Return the viewport's solid shading background color, like the viewport overlay."""
    space_data = getattr(bpy.context, "space_data", None)
    if space_data is None or getattr(space_data, "type", "") != "VIEW_3D":
        return _rgb3(_theme("user_interface.wcol_regular.inner", (0.25, 0.25, 0.25, 1.0)))

    shading = getattr(space_data, "shading", None)
    background_type = getattr(shading, "background_type", "")
    if background_type == "WORLD":
        world = getattr(bpy.context, "scene", None) and getattr(bpy.context.scene, "world", None)
        if world is not None:
            return _rgb3(getattr(world, "horr", THEME_BACK_DEFAULT))
    elif background_type == "VIEWPORT":
        return _rgb3(getattr(shading, "background_color", THEME_BACK_DEFAULT))
    return _rgb3(_theme("user_interface.theme_back", (*THEME_BACK_DEFAULT, 1.0)))


def _overlay_text_color(base_color: tuple[float, ...]) -> tuple[float, float, float, float]:
    """Return opaque text color adjusted for contrast with the viewport background, like show_text/show_stats."""
    rgb = tuple(float(base_color[i]) for i in range(3))
    alpha = float(base_color[3]) if len(base_color) > 3 else 1.0
    distance = math.sqrt(sum((rgb[i] - _viewport_background_color()[i]) ** 2 for i in range(3)))
    if distance < TEXT_BG_DISTANCE:
        lightness = rgb[0] * LUMINANCE_R + rgb[1] * LUMINANCE_G + rgb[2] * LUMINANCE_B
        rgb = tuple(min(1.0, max(0.0, value * (0.33 if lightness > 0.5 else 3.0))) for value in rgb)
    return (rgb[0], rgb[1], rgb[2], alpha)


def _action_slot_is_animated(action, slot_handle) -> bool:
    """Return True when an action holds fcurves for the given slot handle."""
    if action is None:
        return False
    try:
        if getattr(action, "is_empty", False):
            return False
        layers = getattr(action, "layers", None)
        if layers is not None:
            for layer in layers:
                for strip in getattr(layer, "strips", []):
                    if getattr(strip, "type", None) != "KEYFRAME":
                        continue
                    for bag in getattr(strip, "channelbags", []):
                        if slot_handle is not None:
                            try:
                                if getattr(bag, "slot_handle", None) != slot_handle:
                                    continue
                            except (AttributeError, ReferenceError):
                                continue
                        if len(getattr(bag, "fcurves", [])) > 0:
                            return True
            return False
        return len(getattr(action, "fcurves", [])) > 0
    except (AttributeError, ReferenceError):
        return False


def _animdata_is_animated(adt) -> bool:
    """Return True when an AnimData block holds action, NLA, or driver data."""
    if adt is None:
        return False
    try:
        if _action_slot_is_animated(getattr(adt, "action", None), getattr(adt, "action_slot_handle", None)):
            return True
        if len(getattr(adt, "nla_tracks", [])) > 0:
            return True
        return len(getattr(adt, "drivers", [])) > 0
    except (AttributeError, ReferenceError):
        return False


def _camera_anim_flags(cam) -> tuple[bool, bool]:
    """Return (has_anim_data, has_constraint) for a camera, including its parent chain."""
    anim_data = False
    constraint = False
    try:
        if _animdata_is_animated(getattr(cam, "animation_data", None)):
            anim_data = True
        if _animdata_is_animated(getattr(getattr(cam, "data", None), "animation_data", None)):
            anim_data = True
        if len(getattr(cam, "constraints", [])) > 0:
            constraint = True
        seen = set()
        obj = getattr(cam, "parent", None)
        depth = 0
        while obj is not None and depth < 32:
            try:
                key = obj.as_pointer()
            except (AttributeError, ReferenceError):
                return anim_data, constraint
            if key in seen:
                return anim_data, constraint
            seen.add(key)
            if _animdata_is_animated(getattr(obj, "animation_data", None)):
                anim_data = True
            if len(getattr(obj, "constraints", [])) > 0:
                constraint = True
            obj = getattr(obj, "parent", None)
            depth += 1
        return anim_data, constraint
    except (AttributeError, ReferenceError):
        return anim_data, constraint


def _build_info_parts(
    settings,
    scene: bpy.types.Scene,
    active_camera: bpy.types.Object | None,
    cameras: list[bpy.types.Object],
    scroll_range: tuple[int, int] | None = None,
) -> list[str]:
    """Return the footer info text parts for the active camera and the camera list."""
    parts: list[str] = []

    if active_cam := active_camera:
        data = active_cam.data
        cam_type = getattr(data, "type", "PERSP")

        if settings.show_active_camera_name:
            parts.append(active_cam.name)

        if settings.show_camera_type:
            type_labels = {"PERSP": "Perspective", "ORTHO": "Orthographic", "PANO": "Panoramic"}
            parts.append(f"Type: {type_labels.get(cam_type, cam_type)}")

        if cam_type == "PERSP":
            if settings.show_camera_lens:
                lens = getattr(data, "lens", 0)
                lens_unit = getattr(data, "lens_unit", "MILLIMETERS")
                if lens_unit == "FOV":
                    angle = getattr(data, "angle", 0)
                    if angle > 0:
                        parts.append(f"Lens: {math.degrees(angle):.1f}°")
                elif lens > 0:
                    parts.append(f"Lens: {int(lens)} mm")

        if settings.show_camera_sensor:
            sensor_w = getattr(data, "sensor_width", 0)
            sensor_h = getattr(data, "sensor_height", 0)
            sensor_fit = getattr(data, "sensor_fit", "AUTO")

            if sensor_fit == "AUTO":
                render = scene.render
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

            if settings.show_camera_depth_of_field:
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
            if settings.show_camera_lens:
                ortho_scale = getattr(data, "ortho_scale", None)
                if ortho_scale:
                    parts.append(f"Scale: {ortho_scale:.2f}")
        elif cam_type == "PANO":
            if settings.show_camera_lens:
                lens = getattr(data, "lens", 0)
                lens_unit = getattr(data, "lens_unit", "MILLIMETERS")
                if lens_unit == "FOV":
                    angle = getattr(data, "angle", 0)
                    if angle > 0:
                        parts.append(f"Lens: {math.degrees(angle):.1f}°")
                elif lens > 0:
                    parts.append(f"Lens: {int(lens)} mm")

        if settings.show_camera_clip:
            clip_start = getattr(data, "clip_start", 0)
            clip_end = getattr(data, "clip_end", 0)
            if clip_start > 0 and clip_end > 0:
                parts.append(f"Clip: {clip_start:g}-{clip_end:g}")

        if settings.show_camera_collection:
            try:
                collections = [coll.name for coll in getattr(active_cam, "users_collection", [])]
            except (AttributeError, ReferenceError):
                collections = []
            if collections:
                parts.append(f"Collection: {', '.join(collections)}")

    if settings.show_camera_count:
        n = len(cameras)
        count_str = f"Cameras: {n}"
        if scroll_range:
            count_str = f"Cameras: {n} ({scroll_range[0]}/{scroll_range[1]})"
        parts.append(count_str)

        if sel_count := sum(1 for cam in cameras if cam.select_get()):
            parts.append(f"Selected: {sel_count}")

    return parts


def _optimize_grid_columns(
    total_items: int,
    max_cols: int,
    max_rows: int,
    available_width: float,
    tile_width: float,
    gap: float,
) -> int:
    """
    Choose a column count for a vertically scrolling grid.

    Priorities:
        1. Minimize row count.
        2. Prefer a fuller last row.
        3. Minimize empty slots.
        4. Prefer more columns on ties.
        5. Fill available horizontal space.
    """
    if total_items <= 0:
        return 1

    best_c = 1
    best_score = float("inf")

    for c in range(1, max_cols + 1):
        r = math.ceil(total_items / c)

        empty_slots = (c * r) - total_items

        last_row_items = total_items % c
        if last_row_items == 0:
            last_row_items = c

        fill_ratio = last_row_items / c

        score = (
            r * 10.0  # strongly prefer fewer rows
            + empty_slots  # secondary preference
            + (1.0 - fill_ratio) * 5.0  # penalize sparse last rows
        )

        if r > max_rows:
            score += (r - max_rows) * 100.0

        if c > 0 and available_width > 0:
            grid_w = c * tile_width + (c - 1) * gap
            unused_w = max(0.0, available_width - grid_w)
            unused_ratio = unused_w / available_width
            score += unused_ratio * 2.0

        if score < best_score:
            best_score = score
            best_c = c
        elif score == best_score and c > best_c:
            best_c = c

    return best_c


def color_contrast(color: tuple[float, ...], factor: float = 0.85) -> tuple[float, float, float, float]:
    """Derive a solid color from the input color by darkening/lightening it strictly as a 4-element tuple."""
    return (float(color[0] * factor), float(color[1] * factor), float(color[2] * factor), 1.0)
