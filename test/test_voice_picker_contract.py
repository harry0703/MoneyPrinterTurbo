from webui.components.voice_select.contract import event_revision, resolve_event


def test_only_explicit_current_catalog_choices_are_accepted():
    data = {
        "controlId": "voice", "value": "a", "options": [{"value": "a"}, {"value": "b:Male"}],
        "allowCustom": False,
    }
    data["revision"] = event_revision(data)

    def event(action, value):
        return {"revision": data["revision"], "action": action, "value": value}

    assert resolve_event(data, event("select", "b:Male")) == ("b:Male", False)
    assert resolve_event(data, event("select", "unknown")) == ("a", False)
    assert resolve_event(data, event("custom", "unknown"), str) == ("a", False)
    assert resolve_event(data, event("select", ["a"])) == ("a", False)
    assert resolve_event(data, event("native", "")) == ("a", True)
    old_event = event("select", "a")
    data["value"] = "b:Male"
    data["revision"] = event_revision(data)
    assert resolve_event(data, old_event) == ("b:Male", False)
    assert resolve_event(data, None) == ("b:Male", False)


def test_custom_event_requires_explicit_policy():
    data = {
        "controlId": "voice", "value": "minimax:a", "options": [{"value": "minimax:a"}],
        "allowCustom": True,
    }
    data["revision"] = event_revision(data)
    event = {"revision": data["revision"], "action": "custom", "value": "a:Male-voice"}
    assert resolve_event(data, event) == ("minimax:a", False)
    assert resolve_event(data, event, lambda value: "minimax:" + value) == ("minimax:a:Male-voice", False)
    assert resolve_event(data, {**event, "value": " "}, str) == ("minimax:a", False)
