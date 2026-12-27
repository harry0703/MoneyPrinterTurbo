import pytest

from webui.components.grouped_select import normalize_groups


def test_grouped_select_normalizes_labels_and_statuses_without_changing_ids():
    groups = [("Empty", []), ("Group", ["a", "b"]), ("Other", ["c"])]
    labels = {"a": "Alpha", "b": "Beta", "c": "Gamma"}
    assert normalize_groups(groups, labels.get, {"b": "Configured"}) == [
        {"label": "Group", "options": [
            {"value": "a", "label": "Alpha", "status": ""},
            {"value": "b", "label": "Beta", "status": "Configured"},
        ]},
        {"label": "Other", "options": [
            {"value": "c", "label": "Gamma", "status": ""},
        ]},
    ]


@pytest.mark.parametrize("groups", [
    [],
    [("Empty", [])],
    [("A", ["a"]), ("B", ["a"])],
    [("A", [""])],
    [("A", [1])],
])
def test_grouped_select_rejects_invalid_options(groups):
    with pytest.raises(ValueError):
        normalize_groups(groups)


def test_grouped_select_optional_description_preserves_identity():
    assert normalize_groups(
        [("Group", ["a", "b"])], option_descriptions={"a": "model/long"}
    )[0]["options"] == [
        {"value": "a", "label": "a", "status": "", "description": "model/long"},
        {"value": "b", "label": "b", "status": "", "description": ""},
    ]


def test_flat_list_preserves_file_ids_and_duplicate_display_names():
    assert normalize_groups(
        [("", ["a.ttf", "nested/b.ttf"])],
        format_func=lambda _: "Same · Regular",
        option_descriptions={"a.ttf": "a.ttf", "nested/b.ttf": "nested/b.ttf"},
    ) == [
        {"label": "", "options": [
            {"value": "a.ttf", "label": "Same · Regular", "status": "", "description": "a.ttf"},
            {"value": "nested/b.ttf", "label": "Same · Regular", "status": "", "description": "nested/b.ttf"},
        ]},
    ]


def test_disabled_grouped_select_ignores_selection_callback(monkeypatch):
    from types import SimpleNamespace
    from webui.components import grouped_select

    state = {}
    captured = {}

    def component(*args, **kwargs):
        def render(**kwargs):
            captured.update(kwargs)
        return render

    monkeypatch.setattr(grouped_select, "st", SimpleNamespace(
        session_state=state, components=SimpleNamespace(v2=SimpleNamespace(component=component))
    ))
    assert grouped_select.grouped_selectbox(
        "Font", [("", ["a.ttf", "b.ttf"])], "a.ttf", "font", disabled=True
    ) == "a.ttf"
    assert captured["data"]["disabled"] is True
    state["font_component"] = {"selected": "b.ttf"}
    captured["on_selected_change"]()
    assert state["font"] == "a.ttf"

    grouped_select.grouped_selectbox(
        "Font", [("", ["a.ttf", "b.ttf"])], "a.ttf", "font"
    )
    assert captured["data"]["disabled"] is False
    captured["on_selected_change"]()
    assert state["font"] == "b.ttf"
