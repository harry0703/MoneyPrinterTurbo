"""Episode download controls for the "episodes" video source."""

import streamlit as st

from app.services import episode_download

EPISODE_LIST_KEY = "episode_list"
EPISODE_URL_KEY = "episode_list_url"
EPISODE_MATERIALS_KEY = "episode_video_materials"


def _format_duration(duration):
    if not duration:
        return ""
    try:
        total = int(duration)
    except (TypeError, ValueError):
        return ""
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:d}:{seconds:02d}"


def episode_select_label(episode):
    duration = _format_duration(episode.get("duration"))
    title = episode.get("title") or episode.get("id", "")
    if duration:
        return f"{title} ({duration})"
    return title


def render_episode_downloads(*, tr):
    """Render the episode listing/download UI; stores materials in session state."""
    st.caption(tr("Episode Download Help"))

    list_url = st.text_input(
        tr("Episode List URL"),
        key=EPISODE_URL_KEY,
        placeholder="https://www.youtube.com/playlist?list=...",
        help=tr("Episode List URL Help"),
    )

    if st.button(tr("Load Episodes"), key="episode_load_button"):
        try:
            st.session_state[EPISODE_LIST_KEY] = episode_download.list_episodes(list_url)
            st.session_state[EPISODE_MATERIALS_KEY] = []
        except episode_download.EpisodeDownloadError as exc:
            st.session_state[EPISODE_LIST_KEY] = []
            st.session_state[EPISODE_MATERIALS_KEY] = []
            st.error(f"{tr('Episode List Failed')}: {exc}")

    episodes = st.session_state.get(EPISODE_LIST_KEY, [])
    if not episodes:
        return

    options_by_id = {episode["id"]: episode for episode in episodes}
    selected_ids = st.multiselect(
        tr("Select Episodes"),
        options=list(options_by_id),
        default=[episode["id"] for episode in episodes[:1]],
        format_func=lambda episode_id: episode_select_label(options_by_id[episode_id]),
        key="episode_multiselect",
    )

    if st.button(tr("Download Selected Episodes"), key="episode_download_button"):
        try:
            with st.spinner(tr("Downloading Episodes")):
                paths = episode_download.download_episodes(list_url, selected_ids)
            st.session_state[EPISODE_MATERIALS_KEY] = [
                {"provider": "local", "url": path, "duration": None} for path in paths
            ]
            st.success(tr("Episodes Downloaded").format(count=len(paths)))
        except episode_download.EpisodeDownloadError as exc:
            st.session_state[EPISODE_MATERIALS_KEY] = []
            st.error(f"{tr('Episode Download Failed')}: {exc}")

    materials = st.session_state.get(EPISODE_MATERIALS_KEY, [])
    if materials:
        st.caption(tr("Downloaded Episodes").format(count=len(materials)))
