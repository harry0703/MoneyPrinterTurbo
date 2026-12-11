"""Full WebUI browser smoke test; requires the project and Playwright installed."""

import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("MPT_FULL_WEBUI_BROWSER_TESTS") != "1",
    reason="Opt-in full WebUI browser smoke test",
)
playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def webui(tmp_path, request):
    home = tmp_path
    locale, mode = request.param if isinstance(request.param, tuple) else (request.param, None)
    ui_config = f'[ui]\nlanguage = "{locale}"\n'
    if mode == "custom_bgm":
        ui_config += 'bgm_type = "custom"\nbgm_volume = 0.2\n'
    elif mode == "legacy_voice":
        ui_config += 'voice_mode = ["upload"]\ntts_server = "no-voice"\n'
    (home / "config.toml").write_text(ui_config, encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "MPT_HOME": str(home),
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
    }
    # Exercise the server fallback instead of opening a local desktop player.
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    # Use the actual WebUI. Only the unrelated background release check is
    # disabled, and the app receives a fresh example configuration with no keys.
    app = (
        "from unittest.mock import patch; "
        "from streamlit.web.cli import main; "
        "from time import monotonic; "
        "from app.services.version_checker import UpdateCheckSnapshot; "
        "started = []; "
        "deferral = lambda _: (started.append(monotonic()) if not started else None) "
        "or (UpdateCheckSnapshot(complete=True, available_version='999.0.0') "
        "if monotonic() - started[0] >= 4 else UpdateCheckSnapshot(complete=False)); "
        "guard = patch('app.services.version_checker.poll_available_update', side_effect=deferral); "
        "guard.start(); main()"
    )
    if mode == "stub_script":
        app = (
            "from unittest.mock import patch; "
            "patch('app.services.llm.generate_script', return_value='A synthetic story.').start(); "
            "patch('app.services.llm.generate_terms', return_value=['fruit', 'trees']).start(); "
            + app
        )
    with (home / "streamlit.log").open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [
                sys.executable, "-c", app, "run", "webui/Main.py",
                "--server.headless=true", "--server.address=127.0.0.1",
                f"--server.port={port}",
            ],
            cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(60):
                if process.poll() is not None:
                    pytest.fail("Streamlit exited before starting")
                try:
                    with urllib.request.urlopen(f"{url}/_stcore/health", timeout=1):
                        break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.25)
            else:
                pytest.fail("Streamlit did not become healthy")
            yield url, locale
        finally:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.mark.parametrize("width,webui", [(1280, "en"), (800, "zh")], indirect=["webui"])
def test_first_run_settings_and_voice_picker(webui, width):
    url, locale = webui
    translations = json.loads((ROOT / "webui" / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))["Translation"]
    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("MPT_CHROMIUM_EXECUTABLE") or None
        )
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(url + "/") else route.abort(),
        )
        page.goto(url)
        tour = page.locator(".driver-popover")
        expect(tour).to_be_visible(timeout=25000)
        steps = ("Model Settings", "Video Provider", "Audio Provider", "Generate Video")
        next_button = tour.locator(".driver-popover-next-btn")
        provider_buttons = [
            page.locator(
                f".st-key-{key}_{locale}_component .mpt-grouped-select__settings"
            )
            for key in ("main_llm_provider_select", "video_source_select", "tts_server_select")
        ]
        targets = [*provider_buttons, page.locator(".st-key-generate_video_button")]
        for number, step in enumerate(steps, start=1):
            expect(targets[number - 1]).to_have_class(re.compile(r"\bdriver-active-element\b"))
            expect(tour.locator(".driver-popover-title")).to_have_text(
                translations[f"Onboarding {step} Title"]
            )
            expect(tour.locator(".driver-popover-description")).to_have_text(
                translations[f"Onboarding {step} Description"]
            )
            expect(tour.locator(".driver-popover-progress-text")).to_have_text(
                f"{number} / 4"
            )
            if number < len(steps):
                next_button.click()
        expect(next_button).to_have_text(translations["Onboarding Done"])
        for number in (3, 2, 1):
            tour.locator(".driver-popover-prev-btn").click()
            expect(tour.locator(".driver-popover-progress-text")).to_have_text(
                f"{number} / 4"
            )
        # The asynchronous version header can finish while the tour is still
        # highlighting Settings. It must not invalidate the highlighted control.
        expect(page.locator(".mpt-brand__update")).to_be_visible(timeout=15000)
        provider_buttons[0].click(timeout=10000)
        settings = page.get_by_role("dialog", name=translations["Settings"], exact=True)
        expect(settings).to_be_visible()
        expect(page.locator(".driver-overlay")).to_have_count(0)
        panel = settings.get_by_role("tabpanel", name=translations["LLM Settings Tab"])
        panel.get_by_role("searchbox").fill("DeepSeek")
        panel.get_by_role("button", name="DeepSeek", exact=False).first.click()
        expect(panel.get_by_text(translations["Model Name"], exact=False).first).to_be_visible()
        panel.get_by_role("searchbox").fill("Kimi API")
        panel.get_by_role("button", name=translations["llm_provider_label.moonshot"]).click()
        platform = panel.get_by_role("combobox", name=translations["llm_provider_endpoint_selector.moonshot"])
        default_region, other_region = ("global", "china") if locale == "en" else ("china", "global")
        default_label = translations[f"llm_provider_endpoint.moonshot.{default_region}"]
        other_label = translations[f"llm_provider_endpoint.moonshot.{other_region}"]
        expect(platform).to_have_value(default_label)
        platform.click()
        page.get_by_role("option", name=other_label, exact=True).click()
        expect(platform).to_have_value(other_label)
        expected_domain = "platform.kimi.com" if other_region == "china" else "platform.kimi.ai"
        expect(panel.locator(f'a[href^="https://{expected_domain}"]').first).to_be_visible()
        settings.get_by_role("tab", name=translations["Voiceover Service"]).click()
        voice_settings = settings.get_by_role("tabpanel", name=translations["Voiceover Service"])
        expect(voice_settings.get_by_role("searchbox")).to_be_visible()
        voice_settings.get_by_role("searchbox").fill("ElevenLabs")
        voice_settings.get_by_role("button", name="ElevenLabs", exact=True).click()
        expect(voice_settings.get_by_role("button", name=translations["Provider Make Active"])).to_be_visible()
        settings.get_by_role("tab", name=translations["Material API Tab"], exact=True).click()
        materials = settings.get_by_role("tabpanel", name=translations["Material API Tab"])
        materials.get_by_role("searchbox").fill("Pixabay")
        materials.get_by_role("button", name="Pixabay", exact=True).click()
        expect(materials.get_by_role("button", name=translations["Provider Make Active"])).to_be_visible()
        expect(materials.locator(".st-key-pixabay_api_keys_input input")).to_have_attribute("type", "password")
        material_groups = materials.locator(f".st-key-provider_manager_material_group_{locale}")
        material_groups.get_by_text(translations["AI Image"], exact=True).click()
        image_label = translations["OpenAI Compatible Text-to-Image"]
        materials.get_by_role("searchbox").fill(image_label)
        materials.get_by_role("button", name=image_label, exact=False).first.click()
        image_base_url = materials.locator(".st-key-openai_image_base_url_input input")
        image_model = materials.locator(".st-key-openai_image_model_input input")
        expect(image_base_url).to_have_attribute("placeholder", "https://api.openai.com/v1")
        expect(image_base_url).to_have_value("")
        expect(image_model).to_have_attribute("placeholder", "gpt-image-2")
        expect(image_model).to_have_value("")
        material_groups.get_by_text(translations["AI Video"], exact=True).click()
        materials.get_by_role("searchbox").fill("OFox")
        materials.get_by_role("button", name="OFox", exact=False).first.click()
        expect(materials.locator(".st-key-ofox_api_key_input input")).to_have_attribute("type", "password")
        expect(materials.locator(".st-key-ofox_provider_select_" + locale)).to_be_visible()
        if directory := os.getenv("MPT_QA_SCREENSHOTS"):
            page.screenshot(path=Path(directory) / f"provider-settings-{width}.png")
        page.set_viewport_size({"width": 1280, "height": 900})
        settings.get_by_role("tab", name=translations["Auto-Publish Settings"], exact=True).click()
        publishing = settings.get_by_role("tabpanel", name=translations["Auto-Publish Settings"])
        layout = publishing.locator(".st-key-upload_post_settings")
        api_key = layout.locator(".st-key-upload_post_api_key_input input")
        auto_publish = layout.locator(".st-key-upload_post_auto_upload_checkbox")
        desktop_guide = layout.locator(".st-key-upload_post_guide_desktop")
        mobile_guide = layout.locator(".st-key-upload_post_guide_mobile")
        expect(desktop_guide).to_be_visible()
        expect(mobile_guide).to_be_hidden()
        assert api_key.bounding_box()["x"] < desktop_guide.bounding_box()["x"]
        assert api_key.bounding_box()["y"] < auto_publish.bounding_box()["y"]
        if directory:
            page.screenshot(path=Path(directory) / f"upload-post-desktop-{locale}.png")
        page.set_viewport_size({"width": 480, "height": 900})
        expect(desktop_guide).to_be_hidden()
        expect(mobile_guide).to_be_visible()
        guide_link = mobile_guide.locator("a[href='https://app.upload-post.com/api-keys']")
        expect(guide_link).to_be_hidden()
        if directory:
            page.screenshot(path=Path(directory) / f"upload-post-mobile-{locale}.png")
        mobile_guide.locator("summary").click()
        expect(guide_link).to_be_visible()
        bounds = api_key.bounding_box()
        assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 480
        assert mobile_guide.bounding_box()["y"] < bounds["y"]
        page.set_viewport_size({"width": width, "height": 900})
        settings.get_by_role("button", name=re.compile(r"^(Close|关闭)$")).click()
        expect(settings).not_to_be_visible()
        for number, tab in ((2, "Material API Tab"), (3, "Voiceover Service")):
            expect(tour.locator(".driver-popover-progress-text")).to_have_text(
                f"{number} / 4"
            )
            expect(provider_buttons[number - 1]).to_have_class(
                re.compile(r"\bdriver-active-element\b")
            )
            provider_buttons[number - 1].click(timeout=10000)
            expect(settings.get_by_role("tabpanel", name=translations[tab])).to_be_visible()
            expect(page.locator(".driver-overlay")).to_have_count(0)
            settings.get_by_role("button", name=re.compile(r"^(Close|关闭)$")).click()
            expect(settings).not_to_be_visible()
        expect(tour.locator(".driver-popover-progress-text")).to_have_text("4 / 4")
        expect(targets[-1]).to_have_class(re.compile(r"\bdriver-active-element\b"))
        next_button.click()
        expect(page.locator(".driver-overlay")).to_have_count(0)
        assert page.evaluate("localStorage.getItem('stTour-mpt-onboarding-v1')") == "1"
        expect(page.get_by_role("combobox", name=translations["Main LLM Label"], exact=True)).to_contain_text("Kimi")
        expect(page.get_by_role("combobox", name=translations["Video Source"], exact=True)).to_contain_text("Pexels")
        expect(page.get_by_role("combobox", name=translations["Voiceover Service"], exact=True)).to_contain_text("Edge")
        trigger = page.locator(".voice-trigger")
        trigger.click()
        picker = page.locator(".voice-panel")
        expect(picker).to_be_visible()
        language = page.locator(".voice-group-filter").bounding_box()
        gender = page.locator(".voice-gender-filter").bounding_box()
        assert language["width"] > gender["width"] or language["y"] != gender["y"]
        bounds = picker.bounding_box()
        assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width
        if directory := os.getenv("MPT_QA_SCREENSHOTS"):
            page.screenshot(path=Path(directory) / f"voice-picker-{width}.png")
        page.locator(".voice-search").fill("cannot match any known voice")
        expect(page.locator(".voice-empty")).to_be_visible()
        page.keyboard.press("Escape")
        expect(picker).not_to_be_visible()
        trigger.click()
        search = page.locator(".voice-search")
        expect(search).to_have_attribute("placeholder", translations["Voice Search"])
        search.fill("en-US-AriaNeural")
        option = picker.locator(".voice-option")
        expect(option).to_have_count(1)
        option.click()
        expect(trigger).to_contain_text("Aria")
        expect(picker).not_to_be_visible()

        browser.close()


@pytest.mark.parametrize("webui", [("en", "custom_bgm")], indirect=True)
def test_local_upload_generates_downloadable_video(webui, tmp_path):
    """Exercise the real upload, local render, and download path without providers."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("local upload journey requires FFmpeg and ffprobe")
    clip = tmp_path / "fixture-clip.mp4"
    narration = tmp_path / "fixture-narration.wav"
    music = tmp_path / "fixture-music.wav"
    subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "color=c=blue:s=640x480:r=24:d=2", "-an", "-c:v", "libx264",
        "-threads", "1", str(clip),
    ], check=True, timeout=15)
    subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "sine=frequency=440:duration=1.2", "-c:a", "pcm_s16le", str(narration),
    ], check=True, timeout=15)

    subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "sine=frequency=220:duration=1.2", "-c:a", "pcm_s16le", str(music),
    ], check=True, timeout=15)

    url, _ = webui
    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("MPT_CHROMIUM_EXECUTABLE") or None,
        )
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(url + "/") else route.abort())
        page.goto(url)
        close_tour = page.locator(".driver-popover-close-btn")
        expect(close_tour).to_be_visible(timeout=25000)
        # Finish the startup update rerun before opening any dropdown.
        expect(page.locator(".mpt-brand__update")).to_be_visible(timeout=15000)
        close_tour.click()
        expect(page.locator(".driver-overlay")).to_have_count(0)

        source = page.get_by_role("combobox", name="Material Source", exact=True)
        # The component uses a native select; older Chromium opens a system
        # popup instead of rendering clickable options inside the page.
        def upload_after_rerun(widget_key, path):
            uploader = page.locator(f".st-key-{widget_key}")
            expect(uploader).to_be_visible()
            # A conditional widget can mount before Streamlit has finished
            # installing its new widget state. Upload only to the settled UI.
            expect(page.get_by_test_id("stApp")).to_have_attribute(
                "data-test-script-state", "notRunning"
            )
            uploader.locator("input[type=file]").set_input_files(path)

        source.select_option("local")
        expect(source).to_have_value("local")
        upload_after_rerun("local_video_materials_uploader", clip)
        expect(page.get_by_text(clip.name, exact=True)).to_be_visible()

        page.get_by_role("radio", name="Upload", exact=True).click()
        upload_after_rerun("custom_audio_file_uploader", narration)
        expect(page.get_by_text("Custom audio will be used directly.", exact=False)).to_be_visible()
        music_source = page.get_by_role("combobox", name="Background Music Source", exact=True)
        expect(music_source).to_have_value("Custom Background Music")
        upload_after_rerun("custom_bgm_uploader", music)
        expect(page.get_by_text(f"Background music ready: {music.name}", exact=True)).to_be_visible(timeout=20000)
        page.get_by_role("checkbox", name="Enable Subtitles").press("Space")
        expect(page.get_by_role("checkbox", name="Enable Subtitles")).not_to_be_checked()
        script = page.get_by_role("textbox", name="Video Script (Optional)", exact=True)
        script.fill("This is a local rendering test.")
        script.press("Tab")
        page.get_by_role("button", name="Generate Video", exact=True).click()

        terminal = page.get_by_text(re.compile(r"^Video Generation (Completed|Failed)"))
        expect(terminal).to_be_visible(timeout=120000)
        expect(terminal).to_have_text("Video Generation Completed")
        expect(page.locator("video")).to_be_visible()
        with page.expect_download() as result:
            page.get_by_role("button", name="Download Video", exact=True).click()
        downloaded = tmp_path / "browser-download.mp4"
        result.value.save_as(downloaded)
        page.get_by_role("button", name=re.compile(r"^Task Manager(?: · \d+)?$")).click()
        page.get_by_role("button", name="Play", exact=True).click()
        close_preview = page.locator(".st-key-close_task_video_preview button:visible")
        expect(close_preview).to_be_visible()
        expect(page.locator("video:visible")).to_have_count(2)
        close_preview.click()
        expect(close_preview).to_have_count(0)
        expect(page.locator("video:visible")).to_have_count(1)
        page.get_by_role("button", name="Regenerate", exact=True).click()
        restore_dialog = page.get_by_role("dialog", name="Regenerate", exact=True)
        expect(restore_dialog).to_be_visible()
        restore_dialog.get_by_role("button", name="Load Configuration", exact=True).click()
        expect(page.get_by_text(
            "The historical task configuration has been loaded.",
            exact=False,
        )).to_be_visible()
        expect(page.get_by_role("textbox", name="Video Script (Optional)", exact=True)).to_have_value(
            "This is a local rendering test."
        )
        browser.close()

    probe = subprocess.run([
        ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json",
        str(downloaded),
    ], check=True, capture_output=True, text=True, timeout=15)
    media = json.loads(probe.stdout)
    streams = {stream["codec_type"]: stream["codec_name"] for stream in media["streams"]}
    assert streams == {"video": "h264", "audio": "aac"}
    assert 1 <= float(media["format"]["duration"]) < 4

    # The two synthetic WAV inputs have distinct frequencies. An AAC stream
    # by itself does not prove the background track survived the render.
    sample_rate = 8000
    pcm = subprocess.run([
        ffmpeg, "-v", "error", "-i", str(downloaded), "-t", "1",
        "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-",
    ], check=True, capture_output=True, timeout=15).stdout
    samples = [sample for (sample,) in struct.iter_unpack("<h", pcm)]
    for frequency in (220, 440):
        step = 2 * math.pi * frequency / sample_rate
        cosine = sum(sample * math.cos(i * step) for i, sample in enumerate(samples))
        sine = sum(sample * math.sin(i * step) for i, sample in enumerate(samples))
        assert 2 * math.hypot(sine, cosine) / len(samples) > 100


@pytest.mark.parametrize("webui", [("en", "stub_script")], indirect=True)
def test_generated_script_and_keywords_reach_main_fields(webui):
    """Use the real Streamlit UI with a stubbed LLM and no remote calls."""
    url, _ = webui
    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("MPT_CHROMIUM_EXECUTABLE") or None,
        )
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(url + "/") else route.abort(),
        )
        page.goto(url)
        close_tour = page.locator(".driver-popover-close-btn")
        expect(close_tour).to_be_visible(timeout=25000)
        expect(page.locator(".mpt-brand__update")).to_be_visible(timeout=15000)
        close_tour.click()
        subject = page.get_by_role("textbox", name="Video Subject", exact=True)
        subject.fill("An orchard")
        subject.press("Tab")
        page.get_by_role("button", name="Generate Script & Keywords with AI").click()
        expect(page.get_by_role("textbox", name="Video Script (Optional)", exact=True)).to_have_value(
            "A synthetic story."
        )
        expect(page.get_by_role("textbox", name="Video Keywords (English, Optional)", exact=True)).to_have_value(
            "fruit, trees"
        )
        browser.close()


@pytest.mark.parametrize("webui", [("en", "legacy_voice")], indirect=True)
def test_invalid_saved_voice_mode_loads_main_with_legacy_no_voice(webui):
    url, _ = webui
    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("MPT_CHROMIUM_EXECUTABLE") or None,
        )
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(url + "/") else route.abort(),
        )
        page.goto(url)
        expect(page.get_by_role("radio", name="None", exact=True)).to_be_checked(timeout=25000)
        expect(page.get_by_role("combobox", name="Voiceover Service", exact=True)).to_have_count(0)
        tour = page.locator(".driver-popover")
        expect(tour).to_be_visible()
        for number in (2, 3):
            tour.locator(".driver-popover-next-btn").click()
            expect(tour.locator(".driver-popover-progress-text")).to_have_text(f"{number} / 4")
        expect(page.locator(".st-key-voice_mode_control_en")).to_have_class(
            re.compile(r"\bdriver-active-element\b")
        )
        expect(page.get_by_role("button", name="Generate Video", exact=True)).to_be_visible()
        browser.close()
