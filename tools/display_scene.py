"""In-memory lab scene model independent of Tk and BMW software.

Surfaces own tightly packed top-left RGBA8888 pixels.  Layers reference a
surface handle with crop, destination, z-order, visibility and integer alpha.
All mutations validate bounds/lifecycle; batch updates are staged and atomic.
"""
from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass
from typing import Any, Iterable

SCENE_SCHEMA = "entrynav-display-scene/v1"
MAX_CANVAS_WIDTH = 800
MAX_CANVAS_HEIGHT = 480
MAX_RECT_DIMENSION = 4096
MAX_OFFSET = 4096


class SceneError(ValueError):
    """Raised for invalid scene model operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        for name in ("x", "y"):
            if not _is_int(getattr(self, name)):
                raise SceneError("invalid_rect", f"{name} must be an integer")
        for name in ("width", "height"):
            value = getattr(self, name)
            if not _is_int(value) or not 1 <= value <= MAX_RECT_DIMENSION:
                raise SceneError(
                    "invalid_rect", f"{name} must be an integer in 1..{MAX_RECT_DIMENSION}"
                )
        if abs(self.x) > MAX_OFFSET or abs(self.y) > MAX_OFFSET:
            raise SceneError("bounds", "rectangle origin outside lab offset limit")

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def to_list(self) -> list[int]:
        return [self.x, self.y, self.width, self.height]


@dataclass(frozen=True)
class Surface:
    handle: int
    width: int
    height: int
    pixels: bytes

    def __post_init__(self) -> None:
        if not _is_int(self.handle) or self.handle < 1:
            raise SceneError("invalid_handle", "surface handle must be positive integer")
        if not _is_int(self.width) or not 1 <= self.width <= MAX_CANVAS_WIDTH:
            raise SceneError("invalid_dimensions", "surface width outside 800 limit")
        if not _is_int(self.height) or not 1 <= self.height <= MAX_CANVAS_HEIGHT:
            raise SceneError("invalid_dimensions", "surface height outside 480 limit")
        if not isinstance(self.pixels, (bytes, bytearray, memoryview)):
            raise SceneError("invalid_pixels", "pixels must be bytes-like")
        if len(self.pixels) != self.width * self.height * 4:
            raise SceneError("invalid_pixels", "pixel byte length mismatch")
        if not isinstance(self.pixels, bytes):
            object.__setattr__(self, "pixels", bytes(self.pixels))

    @property
    def pixel_sha256(self) -> str:
        return hashlib.sha256(self.pixels).hexdigest()


@dataclass(frozen=True)
class Layer:
    handle: int
    surface_handle: int
    crop: Rect
    destination: Rect
    z_order: int
    visible: bool
    alpha: int

    def __post_init__(self) -> None:
        if not _is_int(self.handle) or self.handle < 1:
            raise SceneError("invalid_handle", "layer handle must be positive integer")
        if not _is_int(self.surface_handle) or self.surface_handle < 1:
            raise SceneError("invalid_handle", "surface handle must be positive integer")
        if not isinstance(self.crop, Rect) or not isinstance(self.destination, Rect):
            raise SceneError("invalid_rect", "crop and destination must be Rect")
        if not _is_int(self.z_order):
            raise SceneError("invalid_z_order", "z_order must be an integer")
        if not isinstance(self.visible, bool):
            raise SceneError("invalid_visibility", "visible must be bool")
        if not _is_int(self.alpha) or not 0 <= self.alpha <= 255:
            raise SceneError("invalid_alpha", "alpha must be an integer in 0..255")


def _validate_layer_bounds(layer: Layer, surface: Surface, scene_width: int, scene_height: int) -> None:
    crop = layer.crop
    if crop.x < 0 or crop.y < 0 or crop.right > surface.width or crop.bottom > surface.height:
        raise SceneError(
            "crop_out_of_bounds",
            f"crop {crop.to_list()} outside surface {surface.width}x{surface.height}",
        )
    dest = layer.destination
    # Destination may be partially or fully outside the canvas (clipping), but
    # must not be absurdly beyond the fixed lab offset bound.
    if abs(dest.x) > MAX_OFFSET + scene_width or abs(dest.y) > MAX_OFFSET + scene_height:
        raise SceneError("destination_out_of_bounds", "destination offset exceeds lab bound")


class SceneModel:
    """Validated, atomic in-memory surface/layer composition scene."""

    def __init__(self, width: int = MAX_CANVAS_WIDTH, height: int = MAX_CANVAS_HEIGHT) -> None:
        if not _is_int(width) or not 1 <= width <= MAX_CANVAS_WIDTH:
            raise SceneError("invalid_dimensions", "scene width outside 800 limit")
        if not _is_int(height) or not 1 <= height <= MAX_CANVAS_HEIGHT:
            raise SceneError("invalid_dimensions", "scene height outside 480 limit")
        self.width = width
        self.height = height
        self._surfaces: dict[int, Surface] = {}
        self._layers: dict[int, Layer] = {}
        self._next_surface = 1
        self._next_layer = 1
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def _require_open(self) -> None:
        if self._closed:
            raise SceneError("scene_closed", "scene is closed")

    def _allocate_handle(self, existing: Iterable[int], requested: int | None, kind: str, next_value: int) -> tuple[int, int]:
        if requested is not None:
            if not _is_int(requested) or requested < 1:
                raise SceneError("invalid_handle", f"{kind} handle must be positive integer")
            if requested in existing:
                raise SceneError("duplicate_id", f"{kind} handle {requested} already exists")
            return requested, next_value
        candidate = next_value
        while candidate in existing:
            candidate += 1
        return candidate, candidate + 1

    def create_surface(
        self,
        width: int,
        height: int,
        pixels: bytes | bytearray | memoryview,
        *,
        handle: int | None = None,
    ) -> int:
        self._require_open()
        assigned, next_value = self._allocate_handle(
            self._surfaces, handle, "surface", self._next_surface
        )
        surface = Surface(assigned, width, height, bytes(pixels) if isinstance(pixels, (bytearray, memoryview)) else pixels)
        self._surfaces[assigned] = surface
        self._next_surface = next_value
        return assigned

    def destroy_surface(self, handle: int) -> None:
        self._require_open()
        if handle not in self._surfaces:
            raise SceneError("invalid_handle", f"unknown surface handle {handle}")
        for layer in self._layers.values():
            if layer.surface_handle == handle:
                raise SceneError(
                    "surface_in_use", f"surface {handle} referenced by layer {layer.handle}"
                )
        del self._surfaces[handle]

    def get_surface(self, handle: int) -> Surface:
        self._require_open()
        if handle not in self._surfaces:
            raise SceneError("invalid_handle", f"unknown surface handle {handle}")
        return self._surfaces[handle]

    def create_layer(
        self,
        surface_handle: int,
        crop: Rect,
        destination: Rect,
        *,
        z_order: int = 0,
        visible: bool = True,
        alpha: int = 255,
        handle: int | None = None,
    ) -> int:
        self._require_open()
        if surface_handle not in self._surfaces:
            raise SceneError("invalid_handle", f"unknown surface handle {surface_handle}")
        assigned, next_value = self._allocate_handle(
            self._layers, handle, "layer", self._next_layer
        )
        layer = Layer(
            handle=assigned,
            surface_handle=surface_handle,
            crop=crop,
            destination=destination,
            z_order=z_order,
            visible=visible,
            alpha=alpha,
        )
        _validate_layer_bounds(layer, self._surfaces[surface_handle], self.width, self.height)
        self._layers[assigned] = layer
        self._next_layer = next_value
        return assigned

    def destroy_layer(self, handle: int) -> None:
        self._require_open()
        if handle not in self._layers:
            raise SceneError("invalid_handle", f"unknown layer handle {handle}")
        del self._layers[handle]

    def get_layer(self, handle: int) -> Layer:
        self._require_open()
        if handle not in self._layers:
            raise SceneError("invalid_handle", f"unknown layer handle {handle}")
        return self._layers[handle]

    def update_layer(
        self,
        handle: int,
        *,
        crop: Rect | None = None,
        destination: Rect | None = None,
        z_order: int | None = None,
        visible: bool | None = None,
        alpha: int | None = None,
        surface_handle: int | None = None,
    ) -> Layer:
        self._require_open()
        if handle not in self._layers:
            raise SceneError("invalid_handle", f"unknown layer handle {handle}")
        old = self._layers[handle]
        new_surface = old.surface_handle if surface_handle is None else surface_handle
        if new_surface not in self._surfaces:
            raise SceneError("invalid_handle", f"unknown surface handle {new_surface}")
        candidate = Layer(
            handle=old.handle,
            surface_handle=new_surface,
            crop=old.crop if crop is None else crop,
            destination=old.destination if destination is None else destination,
            z_order=old.z_order if z_order is None else z_order,
            visible=old.visible if visible is None else visible,
            alpha=old.alpha if alpha is None else alpha,
        )
        _validate_layer_bounds(candidate, self._surfaces[new_surface], self.width, self.height)
        self._layers[handle] = candidate
        return candidate

    def set_layer_visibility(self, handle: int, visible: bool) -> Layer:
        return self.update_layer(handle, visible=visible)

    def set_layer_alpha(self, handle: int, alpha: int) -> Layer:
        return self.update_layer(handle, alpha=alpha)

    def ordered_layers(self, *, visible_only: bool = False) -> list[Layer]:
        self._require_open()
        layers = [
            layer
            for layer in self._layers.values()
            if (layer.visible or not visible_only)
        ]
        return sorted(layers, key=lambda layer: (layer.z_order, layer.handle))

    def surfaces_snapshot(self) -> list[dict[str, Any]]:
        self._require_open()
        return [
            {
                "handle": surface.handle,
                "width": surface.width,
                "height": surface.height,
                "pixel_sha256": surface.pixel_sha256,
            }
            for surface in (self._surfaces[handle] for handle in sorted(self._surfaces))
        ]

    def layers_snapshot(self) -> list[dict[str, Any]]:
        self._require_open()
        return [
            {
                "handle": layer.handle,
                "surface_handle": layer.surface_handle,
                "crop": layer.crop.to_list(),
                "destination": layer.destination.to_list(),
                "z_order": layer.z_order,
                "visible": layer.visible,
                "alpha": layer.alpha,
            }
            for layer in self.ordered_layers()
        ]

    def apply_updates(self, operations: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
        """Apply operations atomically on staged copies; commit only if all valid."""
        self._require_open()
        if not isinstance(operations, list):
            raise SceneError("invalid_update", "operations must be a list")
        staged_surfaces = dict(self._surfaces)
        staged_layers = dict(self._layers)
        staged_next_surface = self._next_surface
        staged_next_layer = self._next_layer

        def staged_alloc(existing, requested, kind, next_value):
            if requested is not None:
                if not _is_int(requested) or requested < 1:
                    raise SceneError("invalid_handle", f"{kind} handle must be positive integer")
                if requested in existing:
                    raise SceneError("duplicate_id", f"{kind} handle {requested} already exists")
                return requested, next_value
            candidate = next_value
            while candidate in existing:
                candidate += 1
            return candidate, candidate + 1

        try:
            for index, operation in enumerate(operations):
                if not isinstance(operation, tuple) or len(operation) != 2:
                    raise SceneError("invalid_update", f"operation {index} must be (name, kwargs)")
                op, kwargs = operation
                if not isinstance(kwargs, dict):
                    raise SceneError("invalid_update", f"operation {index} kwargs must be dict")
                if op == "create_surface":
                    params = dict(kwargs)
                    handle = params.pop("handle", None)
                    assigned, staged_next_surface = staged_alloc(
                        staged_surfaces, handle, "surface", staged_next_surface
                    )
                    surface = Surface(assigned, **params)
                    staged_surfaces[assigned] = surface
                elif op == "destroy_surface":
                    handle = kwargs.get("handle")
                    if handle not in staged_surfaces:
                        raise SceneError("invalid_handle", f"unknown surface handle {handle}")
                    if any(layer.surface_handle == handle for layer in staged_layers.values()):
                        raise SceneError("surface_in_use", f"surface {handle} in use")
                    del staged_surfaces[handle]
                elif op == "create_layer":
                    params = dict(kwargs)
                    handle = params.pop("handle", None)
                    surface_handle = params.pop("surface_handle")
                    if surface_handle not in staged_surfaces:
                        raise SceneError("invalid_handle", f"unknown surface handle {surface_handle}")
                    assigned, staged_next_layer = staged_alloc(
                        staged_layers, handle, "layer", staged_next_layer
                    )
                    params.setdefault("z_order", 0)
                    params.setdefault("visible", True)
                    params.setdefault("alpha", 255)
                    layer = Layer(handle=assigned, surface_handle=surface_handle, **params)
                    _validate_layer_bounds(
                        layer, staged_surfaces[surface_handle], self.width, self.height
                    )
                    staged_layers[assigned] = layer
                elif op == "destroy_layer":
                    handle = kwargs.get("handle")
                    if handle not in staged_layers:
                        raise SceneError("invalid_handle", f"unknown layer handle {handle}")
                    del staged_layers[handle]
                elif op == "update_layer":
                    params = dict(kwargs)
                    handle = params.pop("handle")
                    if handle not in staged_layers:
                        raise SceneError("invalid_handle", f"unknown layer handle {handle}")
                    old = staged_layers[handle]
                    new_surface = params.pop("surface_handle", old.surface_handle)
                    if new_surface not in staged_surfaces:
                        raise SceneError("invalid_handle", f"unknown surface handle {new_surface}")
                    candidate = Layer(
                        handle=old.handle,
                        surface_handle=new_surface,
                        crop=params.pop("crop", old.crop),
                        destination=params.pop("destination", old.destination),
                        z_order=params.pop("z_order", old.z_order),
                        visible=params.pop("visible", old.visible),
                        alpha=params.pop("alpha", old.alpha),
                    )
                    if params:
                        raise SceneError("invalid_update", f"unknown update fields: {sorted(params)}")
                    _validate_layer_bounds(
                        candidate, staged_surfaces[new_surface], self.width, self.height
                    )
                    staged_layers[handle] = candidate
                else:
                    raise SceneError("invalid_update", f"unknown operation {op!r}")
        except (SceneError, TypeError, KeyError, ValueError) as exc:
            if isinstance(exc, SceneError):
                raise
            raise SceneError("invalid_update", f"operation failed: {exc}") from exc
        self._surfaces = staged_surfaces
        self._layers = staged_layers
        self._next_surface = staged_next_surface
        self._next_layer = staged_next_layer
        return {
            "applied": len(operations),
            "surface_count": len(self._surfaces),
            "layer_count": len(self._layers),
        }

    def close(self) -> None:
        self._closed = True

    def snapshot(self) -> dict[str, Any]:
        self._require_open()
        return {
            "schema": SCENE_SCHEMA,
            "width": self.width,
            "height": self.height,
            "closed": self._closed,
            "surfaces": self.surfaces_snapshot(),
            "layers": self.layers_snapshot(),
        }
