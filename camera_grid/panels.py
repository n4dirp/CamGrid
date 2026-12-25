"""Camera Grid UI panels and header draw."""

from bpy.types import Panel

from . import viewport_grid
from .icons import _camera_grid_icon_id
from .presets import CAMGRID_PT_presets

# ---------------------------------------------------------------------------
#  Draw helpers (shared between popup and sidebar panel)
# ---------------------------------------------------------------------------


def draw_filter_section(layout, prefs, props):
    header, body = layout.panel("CAMGRID_PT_camera_grid_filter_list", default_closed=True)
    header.label(text="Filter")
    if body:
        col = body.column()
        row = col.row(align=True)
        row.prop(props, "source_collection", text="")
        row.prop(prefs.settings, "use_filter_camera_collections", text="", icon="CAMERA_DATA")

        col.prop(prefs.settings, "show_hidden_cameras", text="Show Hidden Cameras")
        sub = col.column(align=True)
        sub.active = not prefs.settings.show_hidden_cameras
        sub.prop(prefs.settings, "follow_local_view", text="Follow Local View")


def draw_layout_section(layout, prefs, context):
    header, body = layout.panel("CAMGRID_PT_camera_grid_ui", default_closed=False)
    header.label(text="Overlay")
    if body:
        body.active = viewport_grid.is_grid_active(context)

        col = body.column()
        col.label(text="Alignment")
        col.row().prop(prefs.settings, "alignment", expand=True)

        body.prop(prefs.settings, "master_alpha", text="Opacity")

        col = body.column(heading="Objects", align=True)
        col.prop(prefs.settings, "show_filter_button", text="Camera Filter")
        col.prop(prefs.settings, "show_list_button", text="Camera List")
        col.prop(prefs.settings, "show_add_button", text="Add Camera")

        draw_display_options_section(body, prefs)
        draw_footer_info_section(body, prefs)


def draw_display_options_section(layout, prefs):
    header, body = layout.panel("CAMGRID_PT_camera_grid_display_options", default_closed=False)
    # header.label(text="Switcher")
    header.prop(prefs.settings, "show_camera_buttons", text="Switcher")
    if body:
        body.active = prefs.settings.show_camera_buttons

        col = body.column()
        col.label(text="Display Mode")
        col.prop(prefs.settings, "display_mode", text="")

        col = body.column()
        col.label(text="Options")
        if prefs.settings.display_mode == "THUMBNAILS":
            sub = col.column(align=True)
            sub.prop(prefs.settings, "preview_max_rows", text="Max Rows")
            sub.prop(prefs.settings, "preview_max_columns", text="Max Columns")

            body.prop(prefs.settings, "preview_size", text="Size")

        elif prefs.settings.display_mode == "DOTS":
            sub = col.column(align=True)
            sub.prop(prefs.settings, "dots_max_rows", text="Max Rows")
            sub.prop(prefs.settings, "dots_max_columns", text="Max Columns")
            col.prop(prefs.settings, "show_collection_bar", text="Collection Bar")
        else:
            sub = col.column(align=True)
            sub.prop(prefs.settings, "max_rows", text="Max Rows")
            sub.prop(prefs.settings, "max_columns", text="Max Columns")
            body.prop(prefs.settings, "tile_size", text="Max Width")

        if prefs.settings.display_mode == "THUMBNAILS":
            col = body.column(align=True)
            col.label(text="Objects")
            grid = col.grid_flow(columns=2, row_major=True, align=True)
            grid.prop(prefs.settings, "show_preview_names", text="Camera Name")
            grid.prop(prefs.settings, "show_collection_bar", text="Collection Bar")
            grid.prop(prefs.settings, "use_hide_overlays_in_preview", text="Hide Overlays")
            grid.prop(prefs.settings, "show_status_icons", text="Status Icons")

            col = body.column()
            col.label(text="Thumbnails")
            col.prop(prefs.settings, "generate_previews_in_rendered", text="Generate in Rendered Mode")
            col.prop(prefs.settings, "use_preview_auto_refresh", text="Auto-Refresh")

            if not prefs.settings.use_hide_overlays_in_preview:
                col.prop(prefs.settings, "preview_overlay_resolution", text="Resolution")

        elif prefs.settings.display_mode == "TILES":
            col = body.column(align=True)
            col.label(text="Objects")
            row = col.row()
            row.prop(prefs.settings, "show_collection_bar", text="Collection Bar")
            row.prop(prefs.settings, "show_status_icons", text="Status Icons")


def draw_footer_info_section(layout, prefs):
    header, body = layout.panel("CAMGRID_PT_camera_grid_footer_info", default_closed=False)
    # header.label(text="Text")
    header.prop(prefs.settings, "show_info_text", text="Text")

    if body:
        body.active = prefs.settings.show_info_text

        grid = body.grid_flow(columns=2, row_major=False, align=True)
        grid.prop(prefs.settings, "show_active_camera_name", text="Name")
        grid.prop(prefs.settings, "show_camera_type", text="Type")
        grid.prop(prefs.settings, "show_camera_lens", text="Lens")
        grid.prop(prefs.settings, "show_camera_sensor", text="Sensor")
        grid.prop(prefs.settings, "show_camera_depth_of_field", text="DoF")
        grid.prop(prefs.settings, "show_camera_clip", text="Clip")
        grid.prop(prefs.settings, "show_camera_collection", text="Collection")
        grid.prop(prefs.settings, "show_camera_count", text="Count")

        col = body.column()
        col.label(text="Position")
        col.row().prop(prefs.settings, "footer_position", expand=True)
        if prefs.settings.footer_position == "TOP":
            col.prop(prefs.settings, "footer_multiline")


def draw_interaction_section(layout, prefs):
    header, body = layout.panel("CAMGRID_PT_camera_grid_interaction", default_closed=True)
    header.label(text="Behavior")

    if body:
        col = body.column()
        col.label(text="Scroll Wheel")
        col.row().prop(prefs.settings, "wheel_mode", text="Mouse Wheel", expand=True)

        col = body.column()
        col.label(text="On Switch")
        col.row().prop(prefs.settings, "switch_action", text="")

        body.separator(factor=0.5)
        col = body.column(align=True)
        col.prop(prefs.settings, "use_camera_cycling", text="Cycle Switch Cameras")
        col.prop(prefs.settings, "use_right_click_select", text="Select with Right Click")

        body.operator("camgrid.open_preferences", text="Open Preferences", icon="PREFERENCES")


def draw_frame_camera_section(layout, prefs):
    header, body = layout.panel("CAMGRID_PT_frame_camera", default_closed=True)
    header.label(text="Frame Camera")
    if body:
        col = body.column()
        col.label(text="Reserve Space")
        grid = col.grid_flow(row_major=False, columns=2, align=True)
        grid.prop(prefs.settings, "use_frame_header_margin", text="Header")
        grid.prop(prefs.settings, "use_frame_grid_padding", text="Panel Overlay")
        grid.prop(prefs.settings, "use_frame_toolbar_margin", text="Toolbar")
        grid.prop(prefs.settings, "use_frame_sidebar_margin", text="Sidebar")

        col = body.column(align=True)
        col.prop(prefs.settings, "frame_top_padding", text="Top")
        col.prop(prefs.settings, "frame_horizontal_padding", text="Horizontal")
        col.prop(prefs.settings, "frame_bottom_padding", text="Bottom")

        body.separator(factor=0.5)
        col = body.column()
        col.prop(prefs.settings, "use_custom_frame_size", text="Limit Frame Size")
        if prefs.settings.use_custom_frame_size:
            col = col.column(align=True)
            col.prop(prefs.settings, "custom_frame_width", text="Width")
            col.prop(prefs.settings, "custom_frame_height", text="Height")


# ---------------------------------------------------------------------------
#  Popup panel (shown from the header popover button)
# ---------------------------------------------------------------------------


class CAMGRID_PT_grid_popup(Panel):
    bl_label = "Camera Grid Options"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_ui_units_x = 12

    def draw(self, context):
        layout = self.layout

        prefs = context.preferences.addons.get(__package__).preferences
        props = context.scene.camgrid_props

        row = layout.row()
        row.label(text="Camera Grid")
        CAMGRID_PT_presets.draw_panel_header(row)

        draw_filter_section(layout, prefs, props)
        draw_layout_section(layout, prefs, context)
        draw_interaction_section(layout, prefs)
        draw_frame_camera_section(layout, prefs)


# ---------------------------------------------------------------------------
#  Sidebar panel (shown in the right panel when panel_location == "UI")
# ---------------------------------------------------------------------------


class CAMGRID_PT_grid_sidebar(Panel):
    bl_label = "Camera Grid"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Camera Grid"

    @classmethod
    def poll(cls, context):
        prefs = context.preferences.addons[__package__].preferences
        return prefs.settings.panel_location == "UI"

    def draw_header_preset(self, context):
        """Show the presets menu in the panel header."""
        row = self.layout.row(align=True)
        CAMGRID_PT_presets.draw_panel_header(row)

    def draw(self, context):
        layout = self.layout
        prefs = context.preferences.addons.get(__package__).preferences
        props = context.scene.camgrid_props
        grid_active = viewport_grid.is_grid_active(context)

        row = layout.row(align=True)
        row.operator(
            "camgrid.toggle_grid", text="Camera Grid Overlay", icon_value=_camera_grid_icon_id(), depress=grid_active
        )
        if grid_active and prefs.settings.display_mode == "THUMBNAILS":
            row.operator("camgrid.refresh_previews", text="", icon="FILE_REFRESH")
        layout.operator("camgrid.frame_camera", icon="MOD_LENGTH")

        draw_filter_section(layout, prefs, props)
        draw_layout_section(layout, prefs, context)
        draw_interaction_section(layout, prefs)
        draw_frame_camera_section(layout, prefs)


def draw_grid_header_button(self, context):
    if context.area.type != "VIEW_3D":
        return
    prefs = context.preferences.addons.get(__package__).preferences
    settings = prefs.settings
    if settings.panel_location != "HEADER" and not settings.show_header_toggle:
        return
    row = self.layout.row(align=True)
    grid_active = viewport_grid.is_grid_active(context)
    row.operator("camgrid.toggle_grid", text="", icon_value=_camera_grid_icon_id(), depress=grid_active)
    if settings.panel_location == "HEADER":
        if grid_active and settings.display_mode == "THUMBNAILS":
            row.operator("camgrid.refresh_previews", text="", icon="FILE_REFRESH")
        row.operator("camgrid.frame_camera", text="", icon="MOD_LENGTH")
        row.popover("CAMGRID_PT_grid_popup", text="")
