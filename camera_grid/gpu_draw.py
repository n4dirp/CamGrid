"""GPU drawing helpers for viewport camera grid overlay."""

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from gpu_extras.presets import draw_texture_2d

from .helpers import _alpha_mul, _compute_outline_color, _overlay_text_color, _srgb_to_linear, _theme

GPUStageInterfaceInfo = gpu.types.GPUStageInterfaceInfo
GPUShaderCreateInfo = gpu.types.GPUShaderCreateInfo

# blf.shadow level 6 is FontShadowType::Outline, a 1px dilation of the glyph alpha.
BLF_SHADOW_OUTLINE = 6

# Blender 5.0 added an sRGB to output space conversion to the built-in IMAGE and
# IMAGE_COLOR shaders. 4.5 passes texels through unchanged, so display-referred
# textures need an explicit decode before they reach the sRGB framebuffer.
_IMAGE_SHADER_DECODES_SRGB = bpy.app.version >= (5, 0, 0)

_FILL_SDF_SHADER: gpu.types.GPUShader | None = None
_BORDER_SDF_SHADER: gpu.types.GPUShader | None = None
_PILL_SHADER: gpu.types.GPUShader | None = None
_PILL_BORDER_SHADER: gpu.types.GPUShader | None = None
_TEXTURE_SHADER: gpu.types.GPUShader | None = None

_FILL_VERT_SRC = """
void main() {
    vUv = uv;
    gl_Position = ModelViewProjectionMatrix * vec4(pos, 1.0);
}
"""

_FILL_FRAG_SRC = """
float sdRoundRect(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}
void main() {
    float dist = sdRoundRect(vUv, halfSize, radius);
    float alpha = 1.0 - smoothstep(0.0, 1.0, dist);
    fragColor = vec4(color.rgb, color.a * alpha);
}
"""

_BORDER_FRAG_SRC = """
float sdRoundRect(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}
void main() {
    float bw = min(lineWidth, min(halfSize.x, halfSize.y));
    float r2 = max(0.0, radius - bw);
    float outer = sdRoundRect(vUv, halfSize, radius);
    float inner = sdRoundRect(vUv, halfSize - bw, r2);
    float dist = max(outer, -inner);
    float alpha = 1.0 - smoothstep(0.0, 1.0, dist);
    fragColor = vec4(color.rgb, color.a * alpha);
}
"""

_PILL_FILL_VERT_SRC = """
void main() {
    vUv = uv;
    gl_Position = ModelViewProjectionMatrix * vec4(pos, 1.0);
}
"""

_PILL_FRAG_SRC = """
float sdRoundRect(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}
void main() {
    float r = min(halfSize.x, halfSize.y);
    float dist = sdRoundRect(vUv, halfSize, r);

    // Using -0.5 to 0.5 centers the anti-aliasing exactly on the bounding
    // edge so the capsule accurately fits the provided width and height.
    float alpha = 1.0 - smoothstep(-0.5, 0.5, dist);

    fragColor = vec4(color.rgb, color.a * alpha);
}
"""

_PILL_BORDER_FRAG_SRC = """
float sdRoundRect(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}
void main() {
    float r = min(halfSize.x, halfSize.y);
    float bw = min(lineWidth, min(halfSize.x, halfSize.y));
    float r2 = max(0.0, r - bw);
    float outer = sdRoundRect(vUv, halfSize, r);
    float inner = sdRoundRect(vUv, halfSize - bw, r2);
    float dist = max(outer, -inner);
    float alpha = 1.0 - smoothstep(0.0, 1.0, dist);
    fragColor = vec4(color.rgb, color.a * alpha);
}
"""

_TEXTURE_VERT_SRC = """
void main() {
    vUv = uv;
    gl_Position = ModelViewProjectionMatrix * vec4(pos, 1.0);
}
"""

_TEXTURE_FRAG_SRC = """
vec3 srgb_to_linear(vec3 c) {
    c = max(c, vec3(0.0));
    vec3 lo = c * (1.0 / 12.92);
    vec3 hi = pow((c + 0.055) * (1.0 / 1.055), vec3(2.4));
    return mix(lo, hi, step(vec3(0.04045), c));
}
void main() {
    vec4 texel = texture(image, vUv);
    fragColor = vec4(srgb_to_linear(texel.rgb), texel.a) * color;
}
"""


def _get_sdf_fill_shader() -> gpu.types.GPUShader:
    global _FILL_SDF_SHADER
    if _FILL_SDF_SHADER is None:
        vert_out = GPUStageInterfaceInfo("fill_iface")
        vert_out.smooth("VEC2", "vUv")
        info = GPUShaderCreateInfo()
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.push_constant("VEC4", "color")
        info.push_constant("VEC2", "halfSize")
        info.push_constant("FLOAT", "radius")
        info.vertex_in(0, "VEC3", "pos")
        info.vertex_in(1, "VEC2", "uv")
        info.vertex_out(vert_out)
        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(_FILL_VERT_SRC)
        info.fragment_source(_FILL_FRAG_SRC)
        _FILL_SDF_SHADER = gpu.shader.create_from_info(info)
        del vert_out, info
    return _FILL_SDF_SHADER


def _get_sdf_border_shader() -> gpu.types.GPUShader:
    global _BORDER_SDF_SHADER
    if _BORDER_SDF_SHADER is None:
        vert_out = GPUStageInterfaceInfo("border_iface")
        vert_out.smooth("VEC2", "vUv")
        info = GPUShaderCreateInfo()
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.push_constant("VEC4", "color")
        info.push_constant("VEC2", "halfSize")
        info.push_constant("FLOAT", "radius")
        info.push_constant("FLOAT", "lineWidth")
        info.vertex_in(0, "VEC3", "pos")
        info.vertex_in(1, "VEC2", "uv")
        info.vertex_out(vert_out)
        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(_FILL_VERT_SRC)
        info.fragment_source(_BORDER_FRAG_SRC)
        _BORDER_SDF_SHADER = gpu.shader.create_from_info(info)
        del vert_out, info
    return _BORDER_SDF_SHADER


def _get_pill_shader() -> gpu.types.GPUShader:
    global _PILL_SHADER
    if _PILL_SHADER is None:
        vert_out = GPUStageInterfaceInfo("pill_iface")
        vert_out.smooth("VEC2", "vUv")
        info = GPUShaderCreateInfo()
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.push_constant("VEC4", "color")
        info.push_constant("VEC2", "halfSize")
        info.vertex_in(0, "VEC3", "pos")
        info.vertex_in(1, "VEC2", "uv")
        info.vertex_out(vert_out)
        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(_PILL_FILL_VERT_SRC)
        info.fragment_source(_PILL_FRAG_SRC)
        _PILL_SHADER = gpu.shader.create_from_info(info)
        del vert_out, info
    return _PILL_SHADER


def _get_pill_border_shader() -> gpu.types.GPUShader:
    global _PILL_BORDER_SHADER
    if _PILL_BORDER_SHADER is None:
        vert_out = GPUStageInterfaceInfo("pill_border_iface")
        vert_out.smooth("VEC2", "vUv")
        info = GPUShaderCreateInfo()
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.push_constant("VEC4", "color")
        info.push_constant("VEC2", "halfSize")
        info.push_constant("FLOAT", "lineWidth")
        info.vertex_in(0, "VEC3", "pos")
        info.vertex_in(1, "VEC2", "uv")
        info.vertex_out(vert_out)
        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(_PILL_FILL_VERT_SRC)
        info.fragment_source(_PILL_BORDER_FRAG_SRC)
        _PILL_BORDER_SHADER = gpu.shader.create_from_info(info)
        del vert_out, info
    return _PILL_BORDER_SHADER


def _get_texture_shader() -> gpu.types.GPUShader:
    """Return the texture shader that decodes sRGB before output, creating it on first use."""
    global _TEXTURE_SHADER
    if _TEXTURE_SHADER is None:
        vert_out = GPUStageInterfaceInfo("texture_iface")
        vert_out.smooth("VEC2", "vUv")
        info = GPUShaderCreateInfo()
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.push_constant("VEC4", "color")
        info.vertex_in(0, "VEC3", "pos")
        info.vertex_in(1, "VEC2", "uv")
        info.vertex_out(vert_out)
        info.fragment_out(0, "VEC4", "fragColor")
        info.sampler(0, "FLOAT_2D", "image")
        info.vertex_source(_TEXTURE_VERT_SRC)
        info.fragment_source(_TEXTURE_FRAG_SRC)
        _TEXTURE_SHADER = gpu.shader.create_from_info(info)
        del vert_out, info
    return _TEXTURE_SHADER


def _release_shaders() -> None:
    """Drop shader references on unload so they are recreated on reload."""
    global _FILL_SDF_SHADER, _BORDER_SDF_SHADER, _PILL_SHADER, _PILL_BORDER_SHADER, _TEXTURE_SHADER
    _FILL_SDF_SHADER = None
    _BORDER_SDF_SHADER = None
    _PILL_SHADER = None
    _PILL_BORDER_SHADER = None
    _TEXTURE_SHADER = None


# ------------------------------------------------------------------------
#    Scissor Clipping
# ------------------------------------------------------------------------


def _setup_scissor(x: float, y: float, w: float, h: float) -> bool:
    """Enable the scissor test clipping draws to the rect at *x, y, w, h*.

    Return True while clipping is active. Set the rect before enabling the
    test: scissor_set marks the framebuffer dirty, so the rect write has to
    land before the test toggle for the state flush to reach the driver
    (Blender bugs #113310 / #139646). A degenerate rect or a backend without
    the scissor state leaves the test alone and reports no clipping.
    """
    if w <= 2.0 or h <= 2.0:
        return False
    try:
        gpu.state.scissor_set(int(x), int(y), int(w), int(h))
        gpu.state.scissor_test_set(True)
    except Exception:
        return False
    return True


def _teardown_scissor(clipped: bool) -> None:
    """Disable the scissor test after `_setup_scissor` clipped the content.

    Blender exposes no scissor test query, so teardown restores the full
    viewport rect instead of a saved one; the rect write again precedes the
    toggle so the flush reaches the driver.
    """
    if not clipped:
        return
    try:
        gpu.state.scissor_set(0, 0, 65535, 65535)
        gpu.state.scissor_test_set(False)
    except Exception:
        pass


def _theme_rgba(path: str, default: tuple[float, ...]):
    """Fetch a theme color via _theme, guaranteeing a 4-element RGBA tuple."""
    result = _theme(path, default)
    if len(result) == 3:
        return result + (1.0,)
    return result


def _get_theme_colors():
    return {
        "bg_color": _theme_rgba("user_interface.wcol_toolbar_item.inner", (0.25, 0.25, 0.25, 1.0)),
        "panel_border": _theme_rgba("user_interface.wcol_toolbar_item.outline", (1.0, 1.0, 1.0, 0.02)),
        "tile_default": _theme_rgba("user_interface.wcol_regular.inner", (0.25, 0.25, 0.25, 1.0)),
        "tile_picked": _theme_rgba("user_interface.wcol_regular.inner_sel", (0.28, 0.45, 0.7, 1.0)),
        "border_active": _theme_rgba("view_3d.object_active", (1.0, 0.63, 0.16, 1.0)),
        "border_selected": _theme_rgba("view_3d.object_selected", (0.65, 0.35, 0.0, 1.0)),
        "tile_border": _theme_rgba("user_interface.wcol_regular.outline", (1.0, 1.0, 1.0, 0.02)),
        "scroll_bar": _theme_rgba("user_interface.wcol_scroll.item", (0.35, 0.35, 0.35, 0.75)),
        "scroll_inner": _theme_rgba("user_interface.wcol_scroll.inner", (0.133, 0.133, 0.133, 0.0)),
        "text": _theme_rgba("user_interface.wcol_regular.text_sel", (1.0, 1.0, 1.0, 1.0)),
        "info_text": _theme_rgba("view_3d.space.text_hi", (1.0, 1.0, 1.0, 1.0)),
        "tile_text": _theme_rgba("user_interface.wcol_regular.text_sel", (1.0, 1.0, 1.0, 1.0)),
        "tile_text_inactive": _theme_rgba("user_interface.wcol_regular.text", (1.0, 1.0, 1.0, 1.0)),
        # Menu: the camera list button opens a menu, so it paints with Blender's
        # menu palette rather than the regular tile palette.
        "menu_default": _theme_rgba("user_interface.wcol_menu.inner", (0.275, 0.275, 0.549, 1.0)),
        "menu_picked": _theme_rgba("user_interface.wcol_menu.inner_sel", (0.28, 0.45, 0.7, 0.7)),
        "menu_border": _theme_rgba("user_interface.wcol_menu.outline", (0.239, 0.239, 0.239, 1.0)),
        "menu_text": _theme_rgba("user_interface.wcol_menu.text", (0.902, 0.902, 0.902, 1.0)),
        "menu_text_selected": _theme_rgba("user_interface.wcol_menu.text_sel", (1.0, 1.0, 1.0, 1.0)),
    }


def _resolve_text_shadow(
    text_color: tuple[float, ...], scale: float
) -> tuple[int, tuple[float, float, float, float], tuple[int, int]]:
    """Return the themed text shadow for *text_color*, or an outline shadow when the theme disables it."""
    raw_type = _theme("user_interface.text_shadow_type", 3)
    try:
        shadow_type = int(raw_type)
    except (TypeError, ValueError):
        shadow_type = 3
    if shadow_type == 0:
        return BLF_SHADOW_OUTLINE, _compute_outline_color(text_color), (0, 0)
    raw_color = _theme_rgba("user_interface.text_shadow_color", (0.0, 0.0, 0.0, 0.5))
    shadow_color = (float(raw_color[0]), float(raw_color[1]), float(raw_color[2]), float(raw_color[3]))
    shadow_color = _alpha_mul(shadow_color, text_color[3] if len(text_color) > 3 else 1.0)
    raw_offset = _theme("user_interface.text_shadow_offset", (0, -1))
    try:
        shadow_offset = (int(raw_offset[0] * scale), int(raw_offset[1] * scale))
    except (IndexError, TypeError):
        shadow_offset = (0, -int(scale))
    return shadow_type, shadow_color, shadow_offset


def _draw_text_with_shadow(
    font_id: int,
    text: str,
    x: float,
    y: float,
    color: tuple[float, ...],
    scale: float,
    shadow_type: int = 3,
    shadow_color: tuple[float, ...] | None = None,
    shadow_offset: tuple[int, int] | None = None,
):
    if len(color) == 3:
        color = color + (1.0,)
    if shadow_color is None:
        shadow_color = (0.0, 0.0, 0.0, color[3])
    if shadow_offset is None:
        shadow_offset = (0, -int(scale))
    blf.enable(font_id, blf.SHADOW)
    blf.shadow(font_id, shadow_type, *shadow_color)
    blf.shadow_offset(font_id, shadow_offset[0], shadow_offset[1])
    blf.position(font_id, x, y, 0)
    blf.color(font_id, *color)
    blf.draw(font_id, text)
    blf.disable(font_id, blf.SHADOW)


def _draw_text_with_outline(
    font_id: int, text: str, x: float, y: float, color: tuple[float, ...], base_color: tuple[float, ...] | None = None
):
    """Draw text with the 1px outline Blender uses for viewport overlay text."""
    if base_color is not None:
        color = _overlay_text_color(base_color)
    if len(color) == 3:
        color = color + (1.0,)
    blf.enable(font_id, blf.SHADOW)
    blf.shadow(font_id, BLF_SHADOW_OUTLINE, *_compute_outline_color(color))
    blf.shadow_offset(font_id, 0, 0)
    blf.position(font_id, x, y, 0)
    blf.color(font_id, *color)
    blf.draw(font_id, text)
    blf.disable(font_id, blf.SHADOW)


# ------------------------------------------------------------------------
#    GPU Drawing Helpers
# ------------------------------------------------------------------------


def _draw_filled_rounded_rect(x, y, w, h, r, color):
    if w <= 0 or h <= 0:
        return
    r = max(0, min(r, w / 2, h / 2))

    shader = _get_sdf_fill_shader()
    hw, hh = w / 2, h / 2

    vertices = (
        (x, y, 0.0),
        (x + w, y, 0.0),
        (x + w, y + h, 0.0),
        (x, y + h, 0.0),
    )
    uvs = (
        (-hw, -hh),
        (hw, -hh),
        (hw, hh),
        (-hw, hh),
    )
    batch = batch_for_shader(shader, "TRIS", {"pos": vertices, "uv": uvs}, indices=((0, 1, 2), (2, 3, 0)))

    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix())
    shader.uniform_float("color", _srgb_to_linear(color))
    shader.uniform_float("halfSize", (hw, hh))
    shader.uniform_float("radius", r)
    batch.draw(shader)
    gpu.state.blend_set("NONE")


def _draw_rounded_rect_border(x, y, w, h, r, color, line_width=1.0):
    if w <= 0 or h <= 0:
        return
    r = max(0, min(r, w / 2, h / 2))

    shader = _get_sdf_border_shader()
    hw, hh = w / 2, h / 2

    vertices = (
        (x, y, 0.0),
        (x + w, y, 0.0),
        (x + w, y + h, 0.0),
        (x, y + h, 0.0),
    )
    uvs = (
        (-hw, -hh),
        (hw, -hh),
        (hw, hh),
        (-hw, hh),
    )
    batch = batch_for_shader(shader, "TRIS", {"pos": vertices, "uv": uvs}, indices=((0, 1, 2), (2, 3, 0)))

    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix())
    shader.uniform_float("color", _srgb_to_linear(color))
    shader.uniform_float("halfSize", (hw, hh))
    shader.uniform_float("radius", r)
    shader.uniform_float("lineWidth", line_width)
    batch.draw(shader)
    gpu.state.blend_set("NONE")


def _draw_pill(x, y, w, h, color):
    """Draw a filled pill (capsule) shape using GPU shader."""
    if w <= 0 or h <= 0:
        return

    shader = _get_pill_shader()
    hw, hh = w / 2, h / 2

    # Give the quad 2 pixels of padding to allow the shader room to
    # fully complete its anti-aliasing gradient before the geometry ends.
    pad = 2.0

    vertices = (
        (x - pad, y - pad, 0.0),
        (x + w + pad, y - pad, 0.0),
        (x + w + pad, y + h + pad, 0.0),
        (x - pad, y + h + pad, 0.0),
    )
    uvs = (
        (-hw - pad, -hh - pad),
        (hw + pad, -hh - pad),
        (hw + pad, hh + pad),
        (-hw - pad, hh + pad),
    )

    batch = batch_for_shader(shader, "TRIS", {"pos": vertices, "uv": uvs}, indices=((0, 1, 2), (2, 3, 0)))

    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix())

    shader.uniform_float("color", _srgb_to_linear(color))
    shader.uniform_float("halfSize", (hw, hh))

    batch.draw(shader)
    gpu.state.blend_set("NONE")


def _draw_pill_border(x, y, w, h, color, line_width=1.0):
    """Draw a pill (capsule) border outline using GPU shader."""
    if w <= 0 or h <= 0:
        return

    shader = _get_pill_border_shader()
    hw, hh = w / 2, h / 2

    pad = 2.0

    vertices = (
        (x - pad, y - pad, 0.0),
        (x + w + pad, y - pad, 0.0),
        (x + w + pad, y + h + pad, 0.0),
        (x - pad, y + h + pad, 0.0),
    )
    uvs = (
        (-hw - pad, -hh - pad),
        (hw + pad, -hh - pad),
        (hw + pad, hh + pad),
        (-hw - pad, hh + pad),
    )

    batch = batch_for_shader(shader, "TRIS", {"pos": vertices, "uv": uvs}, indices=((0, 1, 2), (2, 3, 0)))

    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix())
    shader.uniform_float("color", _srgb_to_linear(color))
    shader.uniform_float("halfSize", (hw, hh))
    shader.uniform_float("lineWidth", line_width)

    batch.draw(shader)
    gpu.state.blend_set("NONE")


def _draw_texture_srgb(
    texture, x: float, y: float, w: float, h: float, alpha: float, color: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
) -> None:
    """Draw an sRGB-encoded texture with opacity, decoding it to linear before output."""
    vertices = (
        (x, y, 0.0),
        (x + w, y, 0.0),
        (x + w, y + h, 0.0),
        (x, y + h, 0.0),
    )
    uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    shader = _get_texture_shader()
    batch = batch_for_shader(shader, "TRIS", {"pos": vertices, "uv": uvs}, indices=((0, 1, 2), (2, 3, 0)))

    gpu.state.blend_set("ALPHA")
    try:
        shader.bind()
        shader.uniform_float("ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix())
        shader.uniform_float("color", (float(color[0]), float(color[1]), float(color[2]), float(alpha)))
        shader.uniform_sampler("image", texture)
        batch.draw(shader)
    finally:
        gpu.state.blend_set("NONE")


def _draw_texture_2d_with_alpha(
    texture,
    x: float,
    y: float,
    w: float,
    h: float,
    alpha: float = 1.0,
    srgb: bool = False,
    color: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0),
) -> None:
    """Draw a GPU texture with opacity."""
    if texture is None or w <= 0 or h <= 0 or alpha <= 0.0:
        return
    if srgb and not _IMAGE_SHADER_DECODES_SRGB:
        _draw_texture_srgb(texture, x, y, w, h, alpha, color)
        return
    gpu.state.blend_set("ALPHA")
    try:
        if alpha >= 0.999 and color == (1.0, 1.0, 1.0, 1.0):
            draw_texture_2d(texture, (x, y), w, h)
        else:
            shader = gpu.shader.from_builtin("IMAGE_COLOR")
            coords = ((0, 0), (1, 0), (1, 1), (0, 1))
            batch = batch_for_shader(
                shader, "TRIS", {"pos": coords, "texCoord": coords}, indices=((0, 1, 2), (2, 3, 0))
            )
            gpu.matrix.push()
            try:
                gpu.matrix.translate((x, y))
                gpu.matrix.scale((w, h))
                shader.bind()
                shader.uniform_sampler("image", texture)
                shader.uniform_float("color", (float(color[0]), float(color[1]), float(color[2]), float(alpha)))
                batch.draw(shader)
            finally:
                gpu.matrix.pop()
    finally:
        gpu.state.blend_set("NONE")
