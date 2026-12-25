"""Provide global presets for the camera grid settings."""

from bl_operators.presets import AddPresetBase
from bl_ui.utils import PresetPanel
from bpy.types import Operator, Panel

PRESET_SUBDIR = "camera_grid"

# Captures the add-on id at preset-save time.
ADDON_ID_DEFINE_SNIPPET = (
    "addon_id = next((ext.module for ext in "
    "bpy.context.preferences.addons "
    "if ext.module.endswith('camera_grid')), "
    "'camera_grid')"
)


class CAMGRID_OT_preset_add(AddPresetBase, Operator):
    """Save or remove a camera grid preset for the current settings."""

    bl_idname = "camgrid.preset_add"
    bl_label = "Add Camera Grid Preset"
    bl_description = "Add or remove a preset"
    preset_menu = "CAMGRID_PT_presets"
    preset_defines = [
        ADDON_ID_DEFINE_SNIPPET,
        "settings = bpy.context.preferences.addons[addon_id].preferences.settings",
    ]
    preset_values = [
        # Display.
        "settings.display_mode",
        "settings.alignment",
        "settings.max_rows",
        "settings.max_columns",
        "settings.tile_size",
        "settings.master_alpha",
        # Overlay buttons.
        "settings.show_camera_buttons",
        "settings.show_add_button",
        "settings.show_filter_button",
        "settings.show_list_button",
        # Previews.
        "settings.preview_max_rows",
        "settings.preview_max_columns",
        "settings.preview_size",
        "settings.dots_max_rows",
        "settings.dots_max_columns",
        "settings.use_hide_overlays_in_preview",
        "settings.preview_overlay_resolution",
        "settings.show_preview_names",
        "settings.show_status_icons",
        "settings.show_collection_bar",
        "settings.preview_cache_size",
        "settings.preview_precache_rows",
        "settings.preview_renders_per_tick",
        "settings.use_preview_auto_refresh",
        "settings.auto_refresh_delay",
        "settings.generate_previews_in_rendered",
        # Filtering.
        "settings.use_filter_camera_collections",
        "settings.show_hidden_cameras",
        "settings.follow_local_view",
        # Info text.
        "settings.show_info_text",
        "settings.show_camera_type",
        "settings.show_camera_lens",
        "settings.show_camera_sensor",
        "settings.show_camera_depth_of_field",
        "settings.show_camera_clip",
        "settings.show_active_camera_name",
        "settings.show_camera_collection",
        "settings.show_camera_count",
        "settings.footer_position",
        "settings.footer_multiline",
        # Behavior.
        "settings.switch_action",
        "settings.use_camera_cycling",
        "settings.wheel_mode",
        "settings.use_right_click_select",
        "settings.use_escape_to_close",
        # Frame camera.
        "settings.frame_horizontal_padding",
        "settings.frame_top_padding",
        "settings.frame_bottom_padding",
        "settings.use_frame_grid_padding",
        "settings.use_frame_toolbar_margin",
        "settings.use_frame_sidebar_margin",
        "settings.use_frame_header_margin",
        "settings.use_custom_frame_size",
        "settings.custom_frame_width",
        "settings.custom_frame_height",
        # General.
        "settings.show_by_default",
        "settings.panel_location",
    ]
    preset_subdir = PRESET_SUBDIR


class CAMGRID_PT_presets(PresetPanel, Panel):
    """Manage presets for saving and applying camera grid configurations."""

    bl_label = "Camera Grid Presets"
    preset_subdir = PRESET_SUBDIR
    preset_operator = "script.execute_preset"
    preset_add_operator = "camgrid.preset_add"


classes = (
    CAMGRID_OT_preset_add,
    CAMGRID_PT_presets,
)
