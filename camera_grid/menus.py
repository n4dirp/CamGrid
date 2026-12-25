"""Camera list menu and the camera-switching helpers it shares with the grid."""

import logging

import bpy
from bpy.props import StringProperty
from bpy.types import Context, Menu, Operator

from .grid_layout import _camera_collection_name, _filter_cameras
from .helpers import redraw_ui

logger = logging.getLogger(__package__)


def _switch_to_camera_view(context: Context, area=None):
    area = area or getattr(context, "area", None)
    if area and area.type == "VIEW_3D":
        space = area.spaces.active
        if space and space.type == "VIEW_3D":
            space.region_3d.view_perspective = "CAMERA"


def _set_active_camera(context, cam, area=None) -> None:
    """Set the scene camera and keep a local-view camera view in sync."""
    if context.scene.camera != cam:
        context.scene.camera = cam

    if area is None or area.type != "VIEW_3D":
        return
    space = area.spaces.active
    if space is None or space.type != "VIEW_3D" or space.use_local_camera:
        return

    local_view = space.local_view
    if local_view is None:
        return

    # Blender skips the scene-camera sync while local view is active.
    if space.camera != cam:
        space.camera = cam
    if local_view.camera != cam:
        local_view.camera = cam


def _apply_switch_action(context, area=None, region=None):
    prefs = context.preferences.addons.get(__package__).preferences
    match prefs.settings.switch_action:
        case "CAMERA_VIEW":
            _switch_to_camera_view(context, area)
        case "FRAME":
            try:
                if area and region:
                    with context.temp_override(window=context.window, area=area, region=region):
                        bpy.ops.camgrid.frame_camera("INVOKE_DEFAULT")
                else:
                    bpy.ops.camgrid.frame_camera("INVOKE_DEFAULT")
            except Exception:
                pass


def _menu_cameras(context: Context) -> list[bpy.types.Object]:
    """Return the cameras the camera list menu shows, in grid order.

    Mirrors the grid's own list: the source collection, sorted by collection
    then name, with the same hidden and local-view filtering as the tiles.
    """
    scene = getattr(context, "scene", None)
    if not scene:
        return []
    try:
        prefs = context.preferences.addons.get(__package__).preferences
    except (KeyError, AttributeError, ReferenceError):
        return []
    props = getattr(scene, "camgrid_props", None)
    if not props:
        return []
    cam_col = props.source_collection
    source_objs = cam_col.objects if cam_col else bpy.data.objects
    cameras = sorted(
        (obj for obj in source_objs if obj.type == "CAMERA"),
        key=lambda o: (_camera_collection_name(o), o.name),
    )
    view_layer = getattr(context, "view_layer", None)
    if view_layer is not None and not prefs.settings.show_hidden_cameras:
        cameras = [cam for cam in cameras if cam.name in view_layer.objects]
    area = getattr(context, "area", None)
    space_data = area.spaces.active if area and area.type == "VIEW_3D" else None
    cameras, _local_active, _local_filtered = _filter_cameras(cameras, prefs, view_layer, space_data)
    return cameras


def _menu_collections(context: Context) -> list[bpy.types.Collection]:
    """Return the collections the filter menu lists, in name order.

    Mirrors the source collection picker's poll: with the camera collection
    filter on, only collections holding at least one camera qualify.
    """
    try:
        prefs = context.preferences.addons.get(__package__).preferences
    except (KeyError, AttributeError, ReferenceError):
        prefs = None
    only_with_cameras = prefs is not None and prefs.settings.use_filter_camera_collections
    collections = [
        coll
        for coll in bpy.data.collections
        if not only_with_cameras or any(o.type == "CAMERA" for o in coll.all_objects)
    ]
    return sorted(collections, key=lambda coll: coll.name)


def _open_camera_list_menu(context: Context, area=None, region=None) -> None:
    """Open the camera list menu under this viewport's context."""
    if area is None or area.type != "VIEW_3D":
        return
    space = area.spaces.active
    try:
        with context.temp_override(window=context.window, area=area, region=region, space_data=space):
            bpy.ops.wm.call_menu(name="CAMGRID_MT_camera_list")
    except RuntimeError as error:
        logger.debug("camera list menu: %s", error)


def _open_filter_menu(context: Context, area=None, region=None) -> None:
    """Open the camera filter menu under this viewport's context."""
    if area is None or area.type != "VIEW_3D":
        return
    space = area.spaces.active
    try:
        with context.temp_override(window=context.window, area=area, region=region, space_data=space):
            bpy.ops.wm.call_menu(name="CAMGRID_MT_filter_menu")
    except RuntimeError as error:
        logger.debug("filter menu: %s", error)


class CAMGRID_OT_switch_camera_by_name(Operator):
    """Switch to the camera named by the camera list menu entry."""

    bl_idname = "camgrid.switch_camera_by_name"
    bl_label = "Switch Camera"
    bl_options = {"INTERNAL"}

    camera_name: StringProperty(name="Camera Name", default="")

    def execute(self, context: Context):
        cam = bpy.data.objects.get(self.camera_name)
        if cam is None or cam.type != "CAMERA":
            return {"CANCELLED"}
        area = getattr(context, "area", None)
        region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
        _set_active_camera(context, cam, area)
        _apply_switch_action(context, area, region)
        return {"FINISHED"}


class CAMGRID_OT_set_source_collection(Operator):
    """Set the collection the grid filters its cameras by."""

    bl_idname = "camgrid.set_source_collection"
    bl_label = "Set Source Collection"
    bl_options = {"INTERNAL"}

    collection_name: StringProperty(name="Collection", default="")

    def execute(self, context: Context):
        props = getattr(context.scene, "camgrid_props", None)
        if props is None:
            return {"CANCELLED"}
        coll = bpy.data.collections.get(self.collection_name) if self.collection_name else None
        if self.collection_name and coll is None:
            return {"CANCELLED"}
        props.source_collection = coll
        redraw_ui("VIEW_3D")
        return {"FINISHED"}


class CAMGRID_MT_camera_list(Menu):
    """List the grid's cameras; picking one switches to it."""

    bl_label = "Active Camera"

    def draw(self, context: Context) -> None:
        layout = self.layout
        cameras = _menu_cameras(context)
        if not cameras:
            layout.label(text="No Cameras", icon="INFO")
            return
        active = getattr(context.scene, "camera", None)
        for cam in cameras:
            item = layout.operator(
                "camgrid.switch_camera_by_name",
                text=cam.name,
                icon="RADIOBUT_ON" if cam == active else "RADIOBUT_OFF",
            )
            item.camera_name = cam.name


class CAMGRID_MT_filter_menu(Menu):
    """List the collections the grid can filter its cameras by."""

    bl_label = "Filter by Collection"

    def draw(self, context: Context) -> None:
        layout = self.layout
        props = getattr(context.scene, "camgrid_props", None)
        if props is None:
            return
        current = props.source_collection
        item = layout.operator(
            "camgrid.set_source_collection",
            text="All Cameras",
            icon="RADIOBUT_ON" if current is None else "RADIOBUT_OFF",
        )
        item.collection_name = ""
        for coll in _menu_collections(context):
            item = layout.operator(
                "camgrid.set_source_collection",
                text=coll.name,
                icon="RADIOBUT_ON" if coll == current else "RADIOBUT_OFF",
            )
            item.collection_name = coll.name


classes = (
    CAMGRID_OT_switch_camera_by_name,
    CAMGRID_OT_set_source_collection,
    CAMGRID_MT_camera_list,
    CAMGRID_MT_filter_menu,
)
