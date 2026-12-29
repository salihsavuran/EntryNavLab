"""Host CPU compositor for the in-memory lab scene model.

ARM probes render base frames; overlay surface composition (z-order, crop,
destination scaling, clipping, visibility, alpha blending) remains entirely
host-side CPU code in this lab.  No Tk, LayerManager service or original BMW
software is used.
"""
from __future__ import annotations

import hashlib
from typing import Any

from tools.display_scene import Rect, SceneError, SceneModel

COMPOSITE_SCHEMA = "entrynav-display-composite/v1"
DEFAULT_BACKGROUND = (0, 0, 0, 255)
HOST_SIDE_OPERATIONS = (
    "overlay surface storage and scene validation",
    "layer z-order sorting",
    "crop and nearest-neighbor destination mapping",
    "destination clipping to the lab canvas",
    "visibility hide/show handling",
    "layer alpha and source alpha integer blending",
)


def _validate_background(background: tuple[int, int, int, int]) -> bytes:
    if not isinstance(background, (tuple, list)) or len(background) != 4:
        raise SceneError("invalid_background", "background must contain four RGBA channels")
    values = []
    for channel in background:
        if isinstance(channel, bool) or not isinstance(channel, int) or not 0 <= channel <= 255:
            raise SceneError("invalid_background", "background channels must be uint8")
        values.append(channel)
    return bytes(values)


def composite_scene(
    scene: SceneModel,
    *,
    background: tuple[int, int, int, int] = DEFAULT_BACKGROUND,
) -> bytes:
    """Composite visible layers over background and return top-left RGBA pixels."""
    if not isinstance(scene, SceneModel):
        raise SceneError("invalid_scene", "scene must be SceneModel")
    if scene.closed:
        raise SceneError("scene_closed", "scene is closed")
    bg = _validate_background(background)
    width = scene.width
    height = scene.height
    canvas = bytearray(bg * (width * height))
    for layer in scene.ordered_layers(visible_only=True):
        if layer.alpha == 0:
            continue
        surface = scene.get_surface(layer.surface_handle)
        crop = layer.crop
        dest = layer.destination
        clip_x0 = max(dest.x, 0)
        clip_y0 = max(dest.y, 0)
        clip_x1 = min(dest.right, width)
        clip_y1 = min(dest.bottom, height)
        if clip_x0 >= clip_x1 or clip_y0 >= clip_y1:
            continue
        layer_alpha = layer.alpha
        for dy in range(clip_y0, clip_y1):
            rel_y = dy - dest.y
            src_y = crop.y + (rel_y * crop.height) // dest.height
            src_row = src_y * surface.width * 4
            dst_row = dy * width * 4
            for dx in range(clip_x0, clip_x1):
                rel_x = dx - dest.x
                src_x = crop.x + (rel_x * crop.width) // dest.width
                src_offset = src_row + src_x * 4
                dst_offset = dst_row + dx * 4
                src_a = surface.pixels[src_offset + 3]
                if src_a == 0:
                    continue
                eff_a = (src_a * layer_alpha + 127) // 255
                if eff_a == 0:
                    continue
                inv_a = 255 - eff_a
                dst_a = canvas[dst_offset + 3]
                for channel in range(3):
                    src_c = surface.pixels[src_offset + channel]
                    dst_c = canvas[dst_offset + channel]
                    canvas[dst_offset + channel] = (
                        src_c * eff_a + dst_c * inv_a + 127
                    ) // 255
                canvas[dst_offset + 3] = (
                    eff_a * 255 + dst_a * inv_a + 127
                ) // 255
    return bytes(canvas)


def composite_summary(scene: SceneModel, *, background: tuple[int, int, int, int] = DEFAULT_BACKGROUND) -> dict[str, Any]:
    pixels = composite_scene(scene, background=background)
    visible = scene.ordered_layers(visible_only=True)
    return {
        "schema": COMPOSITE_SCHEMA,
        "width": scene.width,
        "height": scene.height,
        "pixel_count": scene.width * scene.height,
        "pixel_sha256": hashlib.sha256(pixels).hexdigest(),
        "visible_layer_handles": [layer.handle for layer in visible],
        "hidden_layer_handles": [
            layer.handle for layer in scene.ordered_layers() if not layer.visible
        ],
        "host_side_operations": list(HOST_SIDE_OPERATIONS),
        "arm_role": "base frame rendering only; overlay composition is host CPU",
        "tk_or_layermanager_used": False,
        "original_hmi_used": False,
    }


def make_solid_surface(scene: SceneModel, width: int, height: int, rgba: tuple[int, int, int, int]) -> int:
    """Helper creating a solid RGBA surface handle inside a scene."""
    if len(rgba) != 4 or any(
        isinstance(c, bool) or not isinstance(c, int) or not 0 <= c <= 255 for c in rgba
    ):
        raise SceneError("invalid_color", "rgba must contain four uint8 channels")
    return scene.create_surface(width, height, bytes(rgba) * (width * height))
