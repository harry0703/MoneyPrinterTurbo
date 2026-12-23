"""Voice picker frontend bridge; no provider-specific parsing or requests."""
from functools import lru_cache
from pathlib import Path

import streamlit as st

from .contract import event_revision, resolve_event

_ASSETS = Path(__file__).parent



@lru_cache(maxsize=1)
def _read_assets():
    # Load only when the enhanced picker is used. A broken installation
    # must not prevent the standard selector from working.
    return {
        name: (_ASSETS / f"select.{extension}").read_text(encoding="utf-8")
        for name, extension in (("html", "html"), ("css", "css"), ("js", "js"))
    }


def voice_selectbox(data, key, *, normalize_custom=None):
    """Return (selected ID, native fallback requested)."""
    data = {**data, "controlId": f"{key}_control"}
    data["revision"] = event_revision(data)
    # Read assets before emitting a label: a missing asset must leave the
    # native fallback as the only visible selector and help tooltip.
    component = st.components.v2.component("mpt_voice_select", **_read_assets())
    with st.container(key=f"voice_picker_field_{key}", gap="small"):
        st.markdown(data["label"], help=data["help"], width="content")
        result = component(key=f"{key}_component", data=data, on_choice_change=lambda: None)
    return resolve_event(data, getattr(result, "choice", None), normalize_custom)
