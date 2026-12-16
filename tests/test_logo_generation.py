import re

import pytest

from napari_resources import logo_path
from napari_resources.generate_logos import DARK_VARIANT_COLORS, generate_logos


def test_gen_logos(tmp_path):
    generate_logos(tmp_path)

    # every variant/template/mode combination should have produced an svg
    assert list(tmp_path.glob("*.svg"))


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    out = tmp_path_factory.mktemp("logos")
    generate_logos(out)
    return out


def test_logos_are_safe_to_inline(generated):
    """No <style> (it would apply to the whole page), no editor data, page-unique ids."""
    for svg in generated.glob("*.svg"):
        text = svg.read_text("utf-8")
        assert "<style" not in text, svg.name
        assert not re.search(r"inkscape|sodipodi|class=", text), svg.name
        ids = set(re.findall(r'\sid="([^"]+)"', text))
        assert all(i.startswith(f"napari-{svg.stem}-") for i in ids), svg.name
        refs = set(re.findall(r"url\(#([^)]+)\)", text)) | set(re.findall(r'href="#([^"]+)"', text))
        assert refs <= ids, f"{svg.name}: references to missing ids {refs - ids}"


@pytest.mark.parametrize("variant", sorted(DARK_VARIANT_COLORS))
def test_auto_is_light_and_dark_in_one(generated, variant):
    """light-dark(a, b) -> a gives the light logo, -> b the dark one (ids aside)."""
    for template in ("plain", "text"):

        def read(mode):
            text = (generated / f"{variant}-{template}-{mode}.svg").read_text("utf-8")
            return text.replace(f"napari-{variant}-{template}-{mode}-", "ID-")

        auto = read("auto")
        assert f", {DARK_VARIANT_COLORS[variant]})" in auto
        pick = lambda side: re.sub(r"light-dark\(([^,]+), ([^)]+)\)", lambda m: m[side], auto)  # noqa: E731
        assert pick(1) == read("light")
        assert pick(2) == read("dark")


def test_logo_path_auto():
    assert "light-dark(" in logo_path("gradient", "plain", "auto").read_text("utf-8")
