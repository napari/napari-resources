#!/usr/bin/env python3

# /// script
# dependencies = [
#   "click",
#   "lxml",
# ]
# ///

"""Tool to generate all the napari logo variations."""

import copy
import re
import shutil
import subprocess
from importlib import resources
from itertools import product
from pathlib import Path

from lxml import etree

# NOTE: these colors should be without alpha, otherwise for some reason inkscape
#       fucks up and you end up with a random graident instead of a fill O.o
DARK_VARIANT_COLORS = {
    "christmas": "#e3c300",
    "flat": "#ccb98f",
    "gradient": "#ccb98f",
    "halloween": "#cdd7db",
    "jedi": "#00b6e1",
    "mochi": "#83be1e",
    "pierogi": "#dd0c39",
    "pride": "#f4b0c9",
    "round": "#ccb98f",
    "sith": "#00b6e1",
    "workshop": "#ccb98f",
    "monochrome_outline": "#ffffff",
    "monochrome_filled": "#ffffff",
}


fill_color_regex = r"fill:(#.*?);"
stroke_color_regex = r"stroke:(#.*?);"
logo_xpath = ".//*[@inkscape:label='logo']"
napari_text_xpath = ".//*[@inkscape:label='napari']"
border_xpath = ".//*[@inkscape:label='outer-border']"
namespace = {
    "svg": "http://www.w3.org/2000/svg",
    "inkscape": "http://www.inkscape.org/namespaces/inkscape",
}


def _dict_from_svgs(directory):
    """Return a dictionary mapping svg base names (stems) to their full paths."""
    return {svg.stem: svg for svg in sorted(directory.iterdir(), key=lambda p: p.name) if svg.suffix == ".svg"}


def _change_border_color(root, color):
    """Replace outer-border's color with the given color in an svg document.

    `color` is a colour, or a function from the current colour to the new one.
    """
    recolor = color if callable(color) else lambda _: color

    # change the color of the border
    # this affects anything labeled as `outer-border` as well as children nodes
    base_logo_border = root.findall(border_xpath, namespaces=namespace)
    for border in base_logo_border:
        for element in (border, *border.getchildren()):
            if not element.get("style"):
                continue
            new_border_style = re.sub(fill_color_regex, lambda m: f"fill:{recolor(m[1])};", element.get("style"))
            new_border_style = re.sub(stroke_color_regex, lambda m: f"stroke:{recolor(m[1])};", new_border_style)
            element.set("style", new_border_style)

    # change the color of the text if present
    napari_text = root.find(napari_text_xpath, namespaces=namespace)
    if napari_text is not None:
        new_text_style = re.sub(fill_color_regex, lambda m: f"fill:{recolor(m[1])};", napari_text.get("style"))
        napari_text.set("style", new_text_style)


# Inkscape's editor data: not needed to draw the logo.
EDITOR_NAMESPACES = (
    "http://www.inkscape.org/namespaces/inkscape",
    "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "http://creativecommons.org/ns#",
    "http://purl.org/dc/elements/1.1/",
)
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
# <title> too: the templates' "Artboard 1" would show as a tooltip on a page.
REMOVED_ELEMENTS = {"{http://www.w3.org/2000/svg}" + tag for tag in ("style", "metadata", "title")}
class_rule_regex = re.compile(r"\.([\w-]+)\s*\{([^}]*)\}")


def _in_editor_namespace(name):
    return isinstance(name, str) and name.startswith(tuple("{" + ns + "}" for ns in EDITOR_NAMESPACES))


def _make_web_safe(root, id_prefix):
    """Make an svg safe to paste into a web page, drawing exactly as before.

    Pasted inline, an svg's <style> applies to the whole page and its ids
    must be unique in the page. So: the <style> block's class rules become
    attributes on the elements they styled; its ids get `id_prefix`
    (a reference to an id that doesn't exist draws nothing, so it becomes
    `none`); Inkscape's editor data and the leftover <title> go.
    """
    rules = []
    for style in root.iterfind(".//svg:style", namespaces=namespace):
        css = style.text or ""
        rules += class_rule_regex.findall(css)
        if class_rule_regex.sub("", css).strip():
            raise ValueError(f"only .class rules are supported in <style>, got: {css!r}")

    for element in list(root.iter()):
        if element.tag in REMOVED_ELEMENTS or _in_editor_namespace(element.tag):
            element.getparent().remove(element)

    for element in root.iter():
        if not isinstance(element.tag, str):  # comments
            continue
        for name in [name for name in element.attrib if _in_editor_namespace(name)]:
            del element.attrib[name]
        if "-inkscape-" in element.get("style", ""):
            declarations = element.get("style").split(";")
            element.set("style", ";".join(d for d in declarations if not d.strip().startswith("-inkscape-")))
        classes = element.attrib.pop("class", "").split()
        inline = {decl.split(":", 1)[0].strip() for decl in element.get("style", "").split(";") if ":" in decl}
        # A class rule beats an attribute, and the style attribute beats both.
        for name, declarations in rules:
            if name in classes:
                for declaration in filter(str.strip, declarations.split(";")):
                    prop, value = (part.strip() for part in declaration.split(":", 1))
                    if prop not in inline:
                        element.set(prop, value)

    ids = {element.get("id") for element in root.iter() if isinstance(element.tag, str) and element.get("id")}

    def prefixed(match):
        return f"url(#{id_prefix}{match[1]})" if match[1] in ids else "none"

    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if element.get("id"):
            element.set("id", id_prefix + element.get("id"))
        for name, value in element.attrib.items():
            if "url(#" in value:
                element.set(name, re.sub(r"url\(#([^)]+)\)", prefixed, value))
        for name in ("href", XLINK_HREF):
            value = element.get(name)
            if value and value.startswith("#"):
                element.set(name, "#" + id_prefix + value[1:])

    etree.cleanup_namespaces(root)


def _copy_defs(orig, dest):
    """Copy definitions (filters etc) from one svg root to another."""
    orig_defs = orig.find(".//svg:defs", namespaces=namespace)
    dest_defs = dest.find(".//svg:defs", namespaces=namespace)

    for el in orig_defs:
        dest_defs.append(copy.deepcopy(el))


def generate_single_logo(
    variant, template, mode, output_dir, png=False, icons=False, variant_files=None, template_files=None
):
    """Generate a single logo combination."""
    if variant_files is None:
        variant_files = _dict_from_svgs(resources.files("napari_resources.resources.logos.variants"))
    if template_files is None:
        template_files = _dict_from_svgs(resources.files("napari_resources.resources.logos.templates"))
    if variant in variant_files:
        variant_path = variant_files[variant]
    else:
        variant_path = Path(variant)
        if not variant_path.is_file() or variant_path.suffix != ".svg":
            raise ValueError(f"variant must be either one of {set(variant_files)} or a valid svg file. Got {variant}")
        variant = variant_path.stem
    if template in template_files:
        template_path = template_files[template]
    else:
        template_path = Path(template)
        if not template_path.is_file() or template_path.suffix != ".svg":
            raise ValueError(
                f"template must be either one of {set(template_files)} or a valid svg file. Got {template}"
            )
        template = template_path.stem

    if mode == "light":
        color = None
    elif mode in ("dark", "auto"):
        if variant not in DARK_VARIANT_COLORS:
            raise ValueError(
                f"No dark-mode color is defined for variant {variant!r}; pass a custom hex color as the mode instead."
            )
        color = DARK_VARIANT_COLORS[variant]
        if mode == "auto":
            # Both in one file: CSS picks by the page's color-scheme.
            dark = color

            def color(light):
                return f"light-dark({light}, {dark})"

    elif mode.startswith("#") and len(mode) == 7:
        color = mode
        mode = "custom"
    else:
        raise ValueError(f"mode must be either light, dark or auto, or a valid hex color code. Got {mode}")

    # extract the variant logo and color
    variant_root = etree.parse(variant_path).getroot()
    variant_logo = variant_root.find(logo_xpath, namespaces=namespace)

    # find the logo and replace it with the new one
    new_tree = etree.parse(template_path)
    new_root = new_tree.getroot()
    new_logo = new_root.find(logo_xpath, namespaces=namespace)
    new_logo.getparent().replace(new_logo, copy.deepcopy(variant_logo))

    if mode != "light":
        _change_border_color(new_root, color)
    _copy_defs(variant_root, new_root)
    _make_web_safe(new_root, id_prefix=f"napari-{variant}-{template}-{mode}-")

    # generate outputs
    output_svg = output_dir / f"{variant}-{template}-{mode}.svg"
    output_svg.parent.mkdir(parents=True, exist_ok=True)
    new_tree.write(output_svg, pretty_print=True, xml_declaration=True, encoding="utf-8")
    # light-dark() is for browsers; inkscape and imagemagick don't know it.
    if mode == "auto":
        return output_svg
    if png:
        subprocess.run(
            ["inkscape", output_svg, "-o", output_svg.with_suffix(".png")],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    if icons:
        if template == "plain":
            # windows ico file is simple
            subprocess.run(
                [
                    "convert",
                    "-resize",
                    "256x256",
                    "-define",
                    "icon:auto-resize",
                    "-colors",
                    str(256),
                    "-background",
                    "none",
                    output_svg,
                    output_svg.with_suffix(".ico"),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        if template == "padded":
            # macos: we need to actually create all the png size variants
            # and pass them to png2icns
            tmp_icns_dir = output_dir / "icns"
            tmp_icns_dir.mkdir(exist_ok=True)
            for size in (16, 32, 128, 256, 512, 1024):
                subprocess.run(
                    [
                        "inkscape",
                        output_svg,
                        "-w",
                        str(size),
                        "-h",
                        str(size),
                        "-d",
                        str(77),
                        "-o",
                        tmp_icns_dir / f"{size}x{size}.png",
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            subprocess.run(
                [
                    "png2icns",
                    output_svg.with_suffix(".icns"),
                    *[str(p) for p in tmp_icns_dir.iterdir()],
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            shutil.rmtree(tmp_icns_dir)

    return output_svg


def generate_logos(
    output_dir,
    selected_variants=(),
    selected_templates=(),
    selected_modes=(),
    png=False,
    icons=False,
    montage=False,
    quiet=True,
    variants_dir=None,
    templates_dir=None,
):
    """Generate logos based on variants, template and theme.

    Template, variant and mode options may be passed more than once.
    An empty option means all.
    """
    output_dir = Path(output_dir)
    if variants_dir is None:
        variants_dir = resources.files("napari_resources.resources.logos.variants")
    if templates_dir is None:
        templates_dir = resources.files("napari_resources.resources.logos.templates")
    available_templates = _dict_from_svgs(templates_dir)
    available_variants = _dict_from_svgs(variants_dir)
    selected_templates = selected_templates or list(available_templates)
    selected_variants = selected_variants or list(available_variants)
    selected_modes = selected_modes or ("light", "dark", "auto")

    for variant, template, mode in product(selected_variants, selected_templates, selected_modes):
        generated_svg = generate_single_logo(
            variant=variant,
            template=template,
            mode=mode,
            output_dir=output_dir,
            png=png,
            icons=icons,
            variant_files=available_variants,
            template_files=available_templates,
        )
        if not quiet:
            print(f"Generated {generated_svg.stem}")

    if montage:
        subprocess.run(
            ["montage", "*plain-dark.png", "-geometry", "+100+100", "-background", "black", "montage-dark.png"],
            cwd=str(output_dir),
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["montage", "*plain-light.png", "-geometry", "+100+100", "-background", "white", "montage-light.png"],
            cwd=str(output_dir),
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["montage", "montage-*.png", "-geometry", "+0+0", "-tile", "1x", "montage.png"],
            cwd=str(output_dir),
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        (output_dir / "montage-dark.png").unlink()
        (output_dir / "montage-light.png").unlink()


def main() -> None:
    """Generate logos from the command line.

    Requires the ``cli`` extra (``click``), which is imported lazily so the
    module can be used as a library (and by the build hook) without it.
    """
    import click

    templates_dir = resources.files("napari_resources.resources.logos.templates")
    variants_dir = resources.files("napari_resources.resources.logos.variants")

    @click.command(
        context_settings={"help_option_names": ["-h", "--help"], "show_default": True},
    )
    @click.argument(
        "output_dir",
        type=click.Path(exists=True, file_okay=False),
    )
    @click.option(
        "-v",
        "--variant",
        "selected_variants",
        type=str,
        multiple=True,
        help=f"Logo variant to use. Can be either a custom svg path, or one of: {set(_dict_from_svgs(variants_dir))}",
    )
    @click.option(
        "-t",
        "--template",
        "selected_templates",
        type=str,
        multiple=True,
        help=f"Logo template to use. Can be either a custom svg path, or one of: {set(_dict_from_svgs(templates_dir))}",
    )
    @click.option(
        "-m",
        "--mode",
        "selected_modes",
        type=str,
        multiple=True,
        help='Logo mode to generate. Can be either "light" (uses variant base color),'
        '"dark" (must be in the hardcoded mapping), "auto" (both, picked by CSS light-dark() '
        "on web pages), or a custom hex color code (e.g: #a0a0a0)",
    )
    @click.option("-p", "--png", is_flag=True, help="Also generate as png (requires inkscape).")
    @click.option("-i", "--icons", is_flag=True, help="Also generate icons (requires icnsutils).")
    @click.option(
        "--montage",
        is_flag=True,
        help="Generate a montage with all available pngs (requires imagemagick).",
    )
    @click.option("-q", "--quiet", is_flag=True, help="Do not print progress.")
    def cli(**kwargs):
        """Generate logos based on variants, template and theme."""
        generate_logos(**kwargs, templates_dir=templates_dir, variants_dir=variants_dir)

    cli()


if __name__ == "__main__":
    main()
