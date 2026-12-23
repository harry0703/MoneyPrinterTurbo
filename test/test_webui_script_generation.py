"""Render the local script action without making requests to an LLM."""

from streamlit.testing.v1 import AppTest

from webui.features.script import panel


def _show_local_script_action(subject):
    from types import SimpleNamespace

    from webui.features.script.panel import render_local_script_generation

    def read_snapshot(name, operation):
        assert name == "generate_script_and_terms"
        return operation({"llm_provider": "synthetic-provider"})

    render_local_script_generation(
        SimpleNamespace(
            video_subject=subject,
            video_language="en",
            paragraph_number=2,
            video_script_prompt="Use an example",
            custom_system_prompt="Test system prompt",
            match_materials_to_script=True,
        ),
        tr=str,
        run_llm_read_operation=read_snapshot,
    )


def test_local_script_action_uses_one_snapshot_and_sets_script_and_keywords(
    monkeypatch,
):
    calls = []

    def generate_script(**kwargs):
        calls.append(("script", kwargs))
        return "Example script"

    def generate_terms(subject, script, **kwargs):
        calls.append(("terms", {"subject": subject, "script": script, **kwargs}))
        return ["apple", "pear"]

    monkeypatch.setattr(panel.llm, "generate_script", generate_script)
    monkeypatch.setattr(panel.llm, "generate_terms", generate_terms)
    app = AppTest.from_function(_show_local_script_action, args=("Fruit",)).run()
    assert not calls
    app.button(key="auto_generate_script").click().run()
    assert not app.exception
    assert [name for name, _ in calls] == ["script", "terms"]
    assert calls[0][1]["app_config"] is calls[1][1]["app_config"]
    assert calls[0][1]["video_subject"] == calls[1][1]["subject"] == "Fruit"
    assert calls[1][1]["amount"] == 8
    assert calls[1][1]["match_script_order"] is True
    assert app.session_state["video_script"] == "Example script"
    assert app.session_state["video_terms"] == "apple, pear"


def test_failed_script_does_not_request_keywords(monkeypatch):
    calls = []
    monkeypatch.setattr(panel.llm, "generate_script", lambda **kwargs: "")
    monkeypatch.setattr(
        panel.llm, "generate_terms", lambda *args, **kwargs: calls.append(args)
    )
    app = AppTest.from_function(_show_local_script_action, args=("Fruit",)).run()
    app.button(key="auto_generate_script").click().run()
    assert not app.exception
    assert not calls
    assert [item.value for item in app.error] == ["Video Script Generation Failed"]
