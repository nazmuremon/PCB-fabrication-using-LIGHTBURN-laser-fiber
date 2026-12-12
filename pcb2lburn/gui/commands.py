"""Undo commands. Every command mutates the model Document, then asks the
main window to refresh the affected graphics items, so undo/redo covers all
edit operations with a single source of truth."""
from __future__ import annotations

from typing import Dict, List

from PySide6.QtGui import QUndoCommand

from ..core.geometry import Affine, Shape


class _ShapesCommand(QUndoCommand):
    def __init__(self, window, shape_ids: List[int], text: str) -> None:
        super().__init__(text)
        self.window = window
        self.shape_ids = list(shape_ids)

    def _shapes(self) -> List[Shape]:
        by_id = self.window.doc.shapes_by_id()
        return [by_id[i] for i in self.shape_ids if i in by_id]

    def _refresh(self) -> None:
        self.window.refresh_shapes(self.shape_ids)


class TransformCommand(_ShapesCommand):
    """Any exact affine edit: move, rotate, scale, mirror."""

    def __init__(self, window, shape_ids, matrix: Affine, inverse: Affine,
                 text: str) -> None:
        super().__init__(window, shape_ids, text)
        self.matrix = matrix
        self.inverse = inverse

    def redo(self) -> None:
        for s in self._shapes():
            s.transform(self.matrix)
        self._refresh()

    def undo(self) -> None:
        for s in self._shapes():
            s.transform(self.inverse)
        self._refresh()

    @staticmethod
    def move(window, shape_ids, dx: float, dy: float) -> "TransformCommand":
        return TransformCommand(window, shape_ids, Affine.translate(dx, dy),
                                Affine.translate(-dx, -dy),
                                f"Move {len(shape_ids)} shape(s)")

    @staticmethod
    def rotate(window, shape_ids, angle: float, cx: float, cy: float) -> "TransformCommand":
        return TransformCommand(window, shape_ids,
                                Affine.rotate_deg(angle, cx, cy),
                                Affine.rotate_deg(-angle, cx, cy),
                                f"Rotate {angle:g}°")

    @staticmethod
    def scale(window, shape_ids, sx: float, sy: float, cx: float, cy: float) -> "TransformCommand":
        m = Affine.translate(cx, cy) @ Affine.scale(sx, sy) @ Affine.translate(-cx, -cy)
        inv = Affine.translate(cx, cy) @ Affine.scale(1 / sx, 1 / sy) @ Affine.translate(-cx, -cy)
        return TransformCommand(window, shape_ids, m, inv, "Scale")

    @staticmethod
    def mirror(window, shape_ids, horizontal: bool, cx: float, cy: float) -> "TransformCommand":
        sx, sy = (-1.0, 1.0) if horizontal else (1.0, -1.0)
        m = Affine.translate(cx, cy) @ Affine.scale(sx, sy) @ Affine.translate(-cx, -cy)
        return TransformCommand(window, shape_ids, m, m,
                                "Mirror X" if horizontal else "Mirror Y")


class DeleteCommand(_ShapesCommand):
    def __init__(self, window, shape_ids) -> None:
        super().__init__(window, shape_ids, f"Delete {len(shape_ids)} shape(s)")
        # keep original order for exact restore
        self.removed = [(idx, s) for idx, s in enumerate(window.doc.shapes)
                        if s.id in set(shape_ids)]

    def redo(self) -> None:
        ids = {s.id for _i, s in self.removed}
        self.window.doc.shapes = [s for s in self.window.doc.shapes if s.id not in ids]
        self.window.remove_shape_items(list(ids))

    def undo(self) -> None:
        for idx, s in self.removed:
            self.window.doc.shapes.insert(min(idx, len(self.window.doc.shapes)), s)
        self.window.add_shape_items([s for _i, s in self.removed])


class AddShapeCommand(QUndoCommand):
    """Manually added geometry (e.g. a missed pad/hole mask spot)."""

    def __init__(self, window, shape) -> None:
        super().__init__(f"Add spot Ø{2 * getattr(shape, 'rx', 0):.4g} mm")
        self.window = window
        self.shape = shape

    def redo(self) -> None:
        self.window.doc.shapes.append(self.shape)
        self.window.add_shape_items([self.shape])

    def undo(self) -> None:
        self.window.doc.shapes = [s for s in self.window.doc.shapes
                                  if s.id != self.shape.id]
        self.window.remove_shape_items([self.shape.id])


class SetLayerCommand(_ShapesCommand):
    def __init__(self, window, shape_ids, cut_index: int) -> None:
        super().__init__(window, shape_ids, "Assign layer")
        self.new_index = cut_index
        by_id = window.doc.shapes_by_id()
        self.old: Dict[int, int] = {i: by_id[i].cut_index for i in shape_ids
                                    if i in by_id}

    def redo(self) -> None:
        for s in self._shapes():
            s.cut_index = self.new_index
        self.window.refresh_shape_layers(self.shape_ids)

    def undo(self) -> None:
        by_id = self.window.doc.shapes_by_id()
        for i, old in self.old.items():
            if i in by_id:
                by_id[i].cut_index = old
        self.window.refresh_shape_layers(self.shape_ids)
