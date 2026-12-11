"""Font choices must resolve to the file the recursive UI catalog discovered."""

from pathlib import Path
import shutil

from PIL import ImageFont
import pytest

from app.utils.file_security import resolve_path_within_directory

ROOT = Path(__file__).parents[2]


def _catalog(font_dir):
    from webui.features.subtitle.font_catalog import discover_fonts

    return discover_fonts(str(font_dir))


def _copy_font(destination, style):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "resource" / "fonts" / f"Charm-{style}.ttf", destination)


def test_nested_font_option_reaches_native_renderer(tmp_path):
    font_dir = tmp_path / "fonts"
    nested = font_dir / "Brand" / "OnlyNested.ttf"
    _copy_font(nested, "Bold")
    options = _catalog(font_dir)
    assert len(options) == 1
    selected_path = resolve_path_within_directory(str(font_dir), options[0])
    assert Path(selected_path) == nested.resolve()
    assert ImageFont.truetype(selected_path, 30).getname() == ("Charm", "Bold")


def test_duplicate_basenames_keep_distinct_faces_and_root_choice(tmp_path):
    font_dir = tmp_path / "fonts"
    root_font = font_dir / "Shared.ttf"
    nested_font = font_dir / "Brand" / "Shared.ttf"
    _copy_font(root_font, "Regular")
    _copy_font(nested_font, "Bold")
    options = _catalog(font_dir)
    assert "Shared.ttf" in options  # Existing root-level selections stay valid.
    assert len(options) == len(set(options)) == 2
    faces = {
        ImageFont.truetype(
            resolve_path_within_directory(str(font_dir), option), 30
        ).getname()
        for option in options
    }
    assert faces == {("Charm", "Regular"), ("Charm", "Bold")}


def test_nested_catalog_choice_keeps_renderer_containment(tmp_path):
    font_dir = tmp_path / "fonts"
    outside = tmp_path / "outside.ttf"
    _copy_font(outside, "Bold")
    nested = font_dir / "Brand" / "Linked.ttf"
    nested.parent.mkdir(parents=True)
    try:
        nested.symlink_to(outside)
    except OSError:
        pytest.skip("This host does not allow fixture symlinks")
    options = _catalog(font_dir)
    assert len(options) == 1
    with pytest.raises(ValueError):
        resolve_path_within_directory(str(font_dir), options[0])
    from webui.features.subtitle.font_catalog import font_choices

    assert font_choices(str(font_dir), options, "en") == ([], {})


def test_localized_names_and_style_order(tmp_path, monkeypatch):
    from webui.features.subtitle import font_catalog

    for font_id in ("b.ttf", "r.ttf"):
        (tmp_path / font_id).touch()

    def metadata(path, *args):
        style = "Bold" if Path(path).name == "b.ttf" else "Regular"
        return (
            ((16, 3, 0x409, "Example"), (16, 3, 0x404, "範例"),
             (16, 3, 0x804, "示例"), (17, 3, 0x409, style)),
            "Example", style,
        )

    monkeypatch.setattr(font_catalog, "_font_metadata", metadata)
    ids, labels = font_catalog.font_choices(str(tmp_path), ["b.ttf", "r.ttf"], "zh")
    assert ids == ["r.ttf", "b.ttf"]
    assert labels == {"r.ttf": "示例 · 常规", "b.ttf": "示例 · 粗体"}
    assert font_catalog.font_choices(str(tmp_path), ids, "fr")[1] == {
        "r.ttf": "Example · Regular", "b.ttf": "Example · Bold"
    }


def test_duplicate_and_invalid_labels(tmp_path, monkeypatch):
    from webui.features.subtitle import font_catalog

    for font_id in ("a.ttf", "b.ttf", "bad.ttf"):
        (tmp_path / font_id).touch()

    def metadata(path, *args):
        if Path(path).name == "bad.ttf":
            raise ValueError("invalid font")
        return (), "Same", "Italic"

    monkeypatch.setattr(font_catalog, "_font_metadata", metadata)
    ids, labels = font_catalog.font_choices(
        str(tmp_path), ["a.ttf", "b.ttf", "bad.ttf", "missing.ttf"], "en"
    )
    assert set(ids) == {"a.ttf", "b.ttf", "bad.ttf"}
    assert labels["a.ttf"] == "Same · Italic [a.ttf]"
    assert labels["b.ttf"] == "Same · Italic [b.ttf]"
    assert labels["bad.ttf"] == "bad.ttf"


def test_real_font_metadata_and_cache_refresh(tmp_path):
    from webui.features.subtitle import font_catalog

    target = tmp_path / "rename.ttf"
    _copy_font(target, "Bold")
    ids, labels = font_catalog.font_choices(str(tmp_path), [target.name], "en")
    assert ids == [target.name]
    assert labels[target.name] == "Charm · Bold"
    _copy_font(target, "Regular")
    assert font_catalog.font_choices(str(tmp_path), ids, "en")[1][target.name] == "Charm · Regular"
    target.write_bytes(b"not a font")
    assert font_catalog.font_choices(str(tmp_path), ids, "en")[1][target.name] == target.name


def test_ttc_metadata_uses_renderer_face(tmp_path):
    from webui.features.subtitle import font_catalog

    target = tmp_path / "renamed.ttc"
    shutil.copyfile(ROOT / "resource" / "fonts" / "STHeitiMedium.ttc", target)
    stat = target.stat()
    _, family, style = font_catalog._font_metadata(
        str(target), stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns
    )
    assert (family, style) == ImageFont.truetype(str(target), 30, index=0).getname()
    ids, labels = font_catalog.font_choices(str(tmp_path), [target.name], "en")
    assert ids == [target.name]
    assert labels[target.name] != target.name


def test_catalog_accepts_uppercase_and_otf_extensions(tmp_path):
    (tmp_path / "A.TTF").touch()
    (tmp_path / "B.otf").touch()
    (tmp_path / "C.TTC").touch()
    (tmp_path / "D.txt").touch()
    assert _catalog(tmp_path) == ["A.TTF", "B.otf", "C.TTC"]


def test_empty_catalog(tmp_path):
    from webui.features.subtitle.font_catalog import font_choices

    assert font_choices(str(tmp_path), _catalog(tmp_path), "en") == ([], {})


def test_rich_labels_leave_disambiguation_to_file_description(tmp_path, monkeypatch):
    from webui.features.subtitle import font_catalog

    (tmp_path / "a.ttf").touch()
    (tmp_path / "b.ttf").touch()
    monkeypatch.setattr(font_catalog, "_font_metadata", lambda *args: ((), "Same", "Regular"))
    ids, labels = font_catalog.font_choices(
        str(tmp_path), ["b.ttf", "a.ttf"], "en", disambiguate=False
    )
    assert ids == ["a.ttf", "b.ttf"]
    assert labels == {"a.ttf": "Same · Regular", "b.ttf": "Same · Regular"}
