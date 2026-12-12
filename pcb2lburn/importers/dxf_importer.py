"""DXF importer via ezdxf. $INSUNITS is honoured; internal units are mm.

CIRCLE and full ELLIPSE entities become exact LightBurn Ellipse shapes;
everything else goes through ezdxf's path converter, which represents arcs
and splines as cubic beziers (native LightBurn bezier points, not polylines).
DXF is y-up like LightBurn, so no flip is involved.
"""
from __future__ import annotations

import math
import os

from ..core.geometry import (Affine, Document, EllipseShape, PathShape, SubPath,
                             Vertex)
from ..core.units import DXF_INSUNITS_TO_MM
from .base import ImporterError, ImportOptions, ROLE_UNKNOWN


def _require_ezdxf():
    try:
        import ezdxf
        return ezdxf
    except ImportError as exc:  # pragma: no cover
        raise ImporterError(
            "DXF support requires the 'ezdxf' package (pip install ezdxf).") from exc


def _path_to_shape(p, scale: float, layer: str, ci: int) -> PathShape:
    """Convert an ezdxf.path.Path (may contain MoveTo sub-paths) to PathShape."""
    from ezdxf.path import Command

    subpaths = []
    cur = None

    def new_sub(start):
        nonlocal cur
        cur = SubPath([Vertex((start.x * scale, start.y * scale))], False)
        subpaths.append(cur)

    new_sub(p.start)
    for cmd in p.commands():
        if cmd.type == Command.MOVE_TO:
            new_sub(cmd.end)
        elif cmd.type == Command.LINE_TO:
            cur.vertices.append(Vertex((cmd.end.x * scale, cmd.end.y * scale)))
        elif cmd.type == Command.CURVE3_TO:
            # quadratic -> cubic
            p0 = cur.vertices[-1].pt
            q = (cmd.ctrl.x * scale, cmd.ctrl.y * scale)
            e = (cmd.end.x * scale, cmd.end.y * scale)
            c1 = (p0[0] + 2.0 / 3.0 * (q[0] - p0[0]), p0[1] + 2.0 / 3.0 * (q[1] - p0[1]))
            c2 = (e[0] + 2.0 / 3.0 * (q[0] - e[0]), e[1] + 2.0 / 3.0 * (q[1] - e[1]))
            cur.vertices[-1].c_out = c1
            cur.vertices.append(Vertex(e, c_in=c2))
        elif cmd.type == Command.CURVE4_TO:
            cur.vertices[-1].c_out = (cmd.ctrl1.x * scale, cmd.ctrl1.y * scale)
            cur.vertices.append(Vertex((cmd.end.x * scale, cmd.end.y * scale),
                                       c_in=(cmd.ctrl2.x * scale, cmd.ctrl2.y * scale)))

    for sp in subpaths:
        if len(sp.vertices) > 2:
            f, l = sp.vertices[0], sp.vertices[-1]
            if abs(f.pt[0] - l.pt[0]) < 1e-9 and abs(f.pt[1] - l.pt[1]) < 1e-9:
                f.c_in = l.c_in
                sp.vertices.pop()
                sp.closed = True
    return PathShape([sp for sp in subpaths if len(sp.vertices) >= 2],
                     cut_index=ci, role=ROLE_UNKNOWN, source_layer=layer)


def import_dxf(path: str, options: ImportOptions, progress=None) -> Document:
    ezdxf = _require_ezdxf()
    from ezdxf.path import make_path

    try:
        dwg = ezdxf.readfile(path)
    except IOError as exc:
        raise ImporterError(f"Cannot open DXF file: {exc}") from exc
    except ezdxf.DXFStructureError as exc:
        raise ImporterError(f"Malformed DXF file: {exc}") from exc

    doc = Document()
    doc.source_path = path
    insunits = int(dwg.header.get("$INSUNITS", 0))
    scale = DXF_INSUNITS_TO_MM.get(insunits)
    if scale is None:
        raise ImporterError(f"Unsupported DXF $INSUNITS code {insunits}")
    if insunits == 0:
        doc.warnings.append("DXF $INSUNITS is 0 (unitless) — drawing units are "
                            "assumed to be millimetres. Verify dimensions.")

    msp = dwg.modelspace()
    ci = options.cut_index_for(ROLE_UNKNOWN)

    def handle(entity, depth=0):
        etype = entity.dxftype()
        layer = f"DXF layer {entity.dxf.layer}" if entity.dxf.hasattr("layer") else "DXF"
        if etype in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "POINT",
                     "IMAGE", "WIPEOUT", "VIEWPORT", "XLINE", "RAY", "MESH", "3DFACE"):
            doc.warnings.append(f"Skipped unsupported DXF entity {etype}")
            return
        if etype == "INSERT":
            if depth > 16:
                doc.warnings.append("INSERT nesting deeper than 16 levels skipped")
                return
            try:
                for ve in entity.virtual_entities():
                    handle(ve, depth + 1)
            except Exception as exc:
                doc.warnings.append(f"Could not expand block insert: {exc}")
            return
        if etype == "CIRCLE":
            c = entity.dxf.center
            e = EllipseShape(c.x * scale, c.y * scale,
                             entity.dxf.radius * scale, entity.dxf.radius * scale,
                             cut_index=ci, role=ROLE_UNKNOWN, source_layer=layer)
            doc.shapes.append(e)
            return
        if etype == "ELLIPSE" and abs(entity.dxf.end_param - entity.dxf.start_param
                                      - 2 * math.pi) < 1e-9:
            c = entity.dxf.center
            major = entity.dxf.major_axis
            r1 = math.hypot(major.x, major.y) * scale
            r2 = r1 * entity.dxf.ratio
            rot = math.degrees(math.atan2(major.y, major.x))
            e = EllipseShape(c.x * scale, c.y * scale, r1, r2, rot,
                             cut_index=ci, role=ROLE_UNKNOWN, source_layer=layer)
            doc.shapes.append(e)
            return
        try:
            p = make_path(entity)
        except (TypeError, ValueError) as exc:
            doc.warnings.append(f"Skipped DXF entity {etype}: {exc}")
            return
        if len(p) == 0:
            return
        shape = _path_to_shape(p, scale, layer, ci)
        if shape.subpaths:
            doc.shapes.append(shape)

    entities = list(msp)
    for i, entity in enumerate(entities):
        handle(entity)
        if progress and entities and i % 50 == 0:
            progress(int(100 * i / len(entities)))

    if not doc.shapes:
        raise ImporterError("No importable geometry found in the DXF modelspace.")
    if progress:
        progress(100)
    return doc
