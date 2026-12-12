"""Every CutSetting block in any generated .lbrn2 must be identical to the
reference — every element, every attribute, same order. Geometry is NOT
compared against the reference (the files intentionally diverge)."""
import xml.etree.ElementTree as ET

from conftest import REFERENCE_LBRN2, export_text

from pcb2lburn.core.geometry import Document, PathShape
from pcb2lburn.core.template import load_template


def _cutsettings(root):
    out = []
    for cs in root.findall("CutSetting"):
        children = [(c.tag, dict(c.attrib)) for c in cs]
        out.append((dict(cs.attrib), children))
    return out


def test_cutsettings_identical_to_reference(template):
    doc = Document()
    doc.shapes.append(PathShape.from_points(
        [(0, 0), (10, 0), (10, 10), (0, 10)], True,
        cut_index=template.cut_settings[0].index))
    generated = ET.fromstring(export_text(doc, template))
    reference = ET.parse(REFERENCE_LBRN2).getroot()

    gen_cs = _cutsettings(generated)
    ref_cs = _cutsettings(reference)
    # the six reference blocks come first; the generated 'mark' layer is
    # appended after them. Index 6 carries two deliberate user overrides
    # (power 15, 3000 LPI interval); everything else is verbatim.
    assert len(ref_cs) == 6
    assert len(gen_cs) == 7

    for (g_attrs, g_children), (r_attrs, r_children) in zip(gen_cs[:6], ref_cs):
        assert g_attrs == r_attrs
        g_map = {t: a for t, a in g_children}
        index = g_map["index"]["Value"]
        if index == "6":
            r_map = {t: a for t, a in r_children}
            assert g_map.pop("maxPower")["Value"] == "15"
            assert abs(float(g_map.pop("interval")["Value"]) - 25.4 / 3000.0) < 1e-7
            r_map.pop("maxPower")
            assert g_map == r_map, "layer 6 deviates beyond power/interval"
            # ordering of the untouched children is preserved
            assert [t for t, _a in g_children if t not in ("maxPower", "interval")] \
                == [t for t, _a in r_children if t != "maxPower"]
        else:
            assert g_children == r_children, (
                f"CutSetting children differ for {r_attrs}: "
                f"{g_children} != {r_children}")


def test_mask_remove_overrides(template):
    """User-requested: Solder Pad Mask Remove at 3000 LPI, power 15."""
    mask = template.cut_setting_by_index(6)
    assert mask.get("maxPower") == "15"
    interval = float(mask.get("interval"))
    assert abs(25.4 / interval - 3000.0) < 1.0  # lines per inch
    # untouched reference values stay verbatim
    assert mask.get("speed") == "1500"
    assert mask.get("crossHatch") == "1"
    assert mask.get("globalRepeat") == "2"


def test_mark_layer_settings(template):
    mark = template.cut_setting_by_index(2)
    assert mark is not None and mark.name == "mark"
    assert mark.type == "Cut"
    assert mark.get("speed") == "800"
    assert mark.get("maxPower") == "80"
    assert mark.get("numPasses") == "1"
    # unique priority AFTER the reference stages 0..5 — a collision makes
    # LightBurn reshuffle the cut list (mark displaced "Outline Check")
    assert mark.get("priority") == "6"
    ref_priorities = {cs.get("priority") for cs in template.cut_settings
                      if cs.index != 2}
    assert mark.get("priority") not in ref_priorities
    assert mark.get("doOutput") == "0"  # reference convention: off by default


def test_all_reference_indices_present(template):
    assert sorted(template.indices()) == [2, 4, 6, 9, 17, 27, 29]
    names = {cs.index: cs.name for cs in template.cut_settings}
    assert names[9] == "Copper Trace Cut"
    assert names[17] == "Board Cut OUT"
    assert names[2] == "mark"
