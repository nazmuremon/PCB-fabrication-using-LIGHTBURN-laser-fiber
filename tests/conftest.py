import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

REFERENCE_LBRN2 = os.path.join(ROOT, "reference_output.lbrn2")
REFERENCE_DESIGN = os.path.join(ROOT, "reference_design.svg")


@pytest.fixture(scope="session")
def template():
    """Reference template + mark layer + user overrides (as the app uses it)."""
    from pcb2lburn.core.template import apply_workflow_overrides, load_template
    return apply_workflow_overrides(load_template(REFERENCE_LBRN2))


@pytest.fixture()
def square_svg(tmp_path):
    """Synthetic 10 mm x 10 mm SVG (single square filling the page)."""
    p = tmp_path / "square.svg"
    p.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" '
        'viewBox="0 0 10 10"><rect x="0" y="0" width="10" height="10" '
        'fill="black"/></svg>')
    return str(p)


def export_text(doc, template):
    from pcb2lburn.core.lbrn2_writer import build_lbrn2
    return build_lbrn2(doc, template)
