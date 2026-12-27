"""Browser contract tests for the real component assets in the page DOM."""
import os
import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(
    os.environ.get("MPT_BROWSER_TESTS") != "1", reason="Opt-in browser tests",
)
playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect
sync_playwright = playwright_api.sync_playwright

ASSETS = Path(__file__).resolve().parents[2] / "webui/components/grouped_select"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(
            executable_path=os.environ.get("MPT_CHROMIUM_EXECUTABLE") or None,
        )
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    page = browser.new_page(viewport={"width": 480, "height": 600})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_content('''<style>
        :root { --st-text-color: #20242a; --st-background-color: white;
        --st-secondary-background-color: #f1f3f5; --st-primary-color: #f33;
        --st-link-color: #2768a0; --st-font: Arial, sans-serif;
        --st-green-text-color: #237849; }
        #host { width: 360px; }
        </style><div id="host"></div>''')
    # Load the production module without rewriting its exports.
    page.evaluate('''async ({html, css, js}) => {
        const url = URL.createObjectURL(new Blob([js], {type: "text/javascript"}));
        let render;
        try { ({default: render} = await import(url)); }
        finally { URL.revokeObjectURL(url); }
        window.root = document.querySelector("#host");
        root.innerHTML = "<style>" + css + "</style>" + html;
        window.events = [];
        window.data = {
            label: "素材来源", settingsLabel: "配置服务商", controlId: "source",
            value: "b", selectionNote: "未配置", groups: [
                {label: "视频素材库", options: [
                    {value: "a", label: "Pexels", status: "已配置"},
                    {value: "b", label: "Pixabay", status: ""}]},
                {label: "AI 视频", options: [
                    {value: "c", label: "Seedance", status: "已配置"}]},
                {label: "本地文件", options: [
                    {value: "local", label: "本地文件", status: ""}]},
            ]
        };
        window.draw = () => {
            window.cleanup?.();
            window.cleanup = render({data, parentElement: root,
                setTriggerValue: (...args) => events.push(args)});
        };
        draw();
    }''', {name: (ASSETS / f"select.{name}").read_text(encoding="utf-8")
           for name in ("html", "css", "js")})
    yield page
    page.close()
    assert not errors, errors


def test_enhanced_picker_selection_and_lifecycle(page):
    select = page.get_by_role("combobox", name="素材来源")
    expect(page.locator(".is-enhanced")).to_have_count(1)
    expect(select).to_have_attribute("aria-describedby", "source_status")
    expect(page.locator("selectedcontent")).to_have_text("Pixabay")
    select.click()
    assert select.evaluate("s => s.matches(':open')")
    page.locator('option[value="a"]').click()
    expect(select).to_have_value("a")
    assert page.evaluate("events") == [["selected", "a"]]
    page.evaluate("data.value='a'; data.selectionNote=''; draw()")
    expect(page.locator("selectedcontent")).to_have_text("Pexels 已配置")
    select.focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(select).to_have_value("b")
    assert page.evaluate("events.at(-1)") == ["selected", "b"]
    page.evaluate("data.value='b'; draw(); data.value='c'; draw()")
    expect(select).to_have_value("c")
    expect(page.locator("selectedcontent")).to_have_text("Seedance 已配置")
    select.click()
    page.keyboard.press("Escape")
    assert not select.evaluate("s => s.matches(':open')")
    page.evaluate("window.oldOption=root.querySelector('option'); draw(); draw()")
    assert page.evaluate("oldOption === root.querySelector('option')")
    page.evaluate("data.groups[1].options[0].status=''; draw()")
    expect(select).to_have_value("c")
    expect(page.locator("selectedcontent")).to_have_text("Seedance")
    page.evaluate("data.groups[1].options[0].status='已配置'; draw()")
    expect(page.locator("selectedcontent")).to_have_text("Seedance 已配置")
    page.get_by_role("button", name="配置服务商").click()
    assert page.evaluate("events") == [["selected", "a"], ["selected", "b"], ["settings", True]]


def test_enhanced_picker_narrow_layout_and_dark_theme(page):
    select = page.locator("select")
    page.evaluate("""document.querySelector('#host').style.width='160px';
        data.value='a'; data.selectionNote=''; draw()""")
    height = select.bounding_box()["height"]
    page.evaluate("""data.groups[0].options[0].label='A very long localized provider name';
        data.groups[0].options[0].status='Configurado e validado para esta conta'; draw()""")
    assert select.bounding_box()["height"] <= height + 1
    assert select.evaluate("s => s.scrollWidth <= s.clientWidth + 1")
    assert page.locator("selectedcontent .mpt-grouped-select__option-status").evaluate(
        "s => getComputedStyle(s).whiteSpace === 'nowrap'"
    )
    page.evaluate("""document.documentElement.style.setProperty('--st-background-color','#15171a');
        document.documentElement.style.setProperty('--st-text-color','#e9ecef');
        document.documentElement.style.setProperty('--st-secondary-background-color','#272a30');
        document.documentElement.style.colorScheme='dark'""")
    select.click()
    assert select.evaluate("s => getComputedStyle(s,'::picker(select)').backgroundColor") == "rgb(21, 23, 26)"
    page.keyboard.press("Escape")


def test_trigger_uses_streamlit_theme_and_shared_chevron(page):
    select = page.locator("select")
    assert select.evaluate("s => getComputedStyle(s).height") == "40px"
    assert select.evaluate("s => getComputedStyle(s).borderRadius") == "8px"
    assert select.evaluate("s => getComputedStyle(s).borderColor") == "rgb(241, 243, 245)"
    control = page.locator(".mpt-grouped-select__control")
    arrow = control.evaluate("""e => {
        const style = getComputedStyle(e, '::after');
        return [style.width, style.height, style.insetInlineEnd, style.clipPath];
    }""")
    assert arrow[:3] == ["20px", "20px", "9px"]
    assert arrow[3].startswith("polygon(")
    page.evaluate("""document.documentElement.style.setProperty('--st-base-radius','12px');
        document.documentElement.style.setProperty('--st-widget-border-color','#667788')""")
    assert select.evaluate("s => getComputedStyle(s).borderRadius") == "12px"
    assert select.evaluate("s => getComputedStyle(s).borderColor") == "rgb(102, 119, 136)"
    select.focus()
    assert select.evaluate("s => getComputedStyle(s).borderColor") == "rgb(255, 51, 51)"
    page.evaluate("root.querySelector('select').blur()")
    assert select.evaluate("s => getComputedStyle(s).borderColor") == "rgb(102, 119, 136)"


def test_descriptions_keep_trigger_height_and_native_fallback(page):
    select = page.locator("select")
    page.evaluate("""data.showDescriptions=true;
        data.groups[0].options[0].description='model-' + 'x'.repeat(100);
        data.value='a'; draw()""")
    expect(page.locator("selectedcontent .mpt-grouped-select__option-description")).to_contain_text("model-")
    assert select.evaluate("s => getComputedStyle(s).height") == "56px"
    expect(select).to_have_attribute("title", "Pexels · model-" + "x" * 100 + " · 已配置")
    page.evaluate("data.value='b'; draw()")
    assert select.evaluate("s => getComputedStyle(s).height") == "40px"
    expect(page.locator("selectedcontent .mpt-grouped-select__option-description")).to_have_count(0)
    page.evaluate("""data.value='a'; data.groups[0].options[0].description='new-model'; draw()""")
    expect(page.locator("selectedcontent .mpt-grouped-select__option-description")).to_have_text("new-model")
    page.evaluate("""const original=CSS.supports.bind(CSS);
        CSS.supports=(...args)=>args[0]==='appearance' && args[1]==='base-select'
            ? false : original(...args); draw()""")
    expect(page.locator('option[value="a"]')).to_have_text("Pexels · new-model · 已配置")
    expect(select).to_have_value("a")


def test_classic_fallback_keeps_status_and_events(page):
    page.evaluate('''const original = CSS.supports.bind(CSS);
        CSS.supports = (...args) => args[0] === "appearance" && args[1] === "base-select"
            ? false : original(...args);
        data.value = "a"; draw(); draw()''')
    expect(page.locator(".is-enhanced")).to_have_count(0)
    expect(page.locator("selectedcontent")).to_have_count(0)
    expect(page.locator('option[value="a"]')).to_have_text("Pexels · 已配置")
    select = page.locator("select")
    expect(select).to_have_value("a")
    select.select_option("local")
    assert page.evaluate("events") == [["selected", "local"]]


def test_streamlit_round_trip(browser, tmp_path):
    """Exercise the real Components v2 bridge in a minimal Streamlit app."""
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import urlopen

    pytest.importorskip("streamlit")
    repo_root = ASSETS.parents[2]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = tmp_path / "app.py"
    app.write_text(f'''import sys
sys.path.insert(0, {str(repo_root)!r})
import streamlit as st
from webui.components.grouped_select import grouped_selectbox
from app.providers.tts.voices import VoiceOption
from webui.features.audio.voice_select import render_voice_select

if st.button("Configure B"):
    st.session_state["configured"] = True

selected = grouped_selectbox(
    "Material source", [("Stock", ["a", "b"]), ("Local", ["local"])], "a",
    key="source", format_func={{"a": "Pexels", "b": "Pixabay", "local": "Local"}}.get,
    option_statuses={{"b": "Configured"}} if st.session_state.get("configured") else {{}},
    settings_label="Configure provider",
    on_settings=lambda: st.session_state.update(settings_open=True),
)
st.write("Selected: " + selected)
voice_selected = grouped_selectbox(
    "Voice provider", [("Cloud", ["a", "b"])], "a",
    key="voice", format_func={{"a": "Edge", "b": "ElevenLabs"}}.get,
    settings_label="Configure voice",
    on_settings=lambda: st.session_state.update(voice_settings_open=True),
)
st.write("Voice: " + voice_selected)
if st.session_state.get("voice_settings_open"):
    st.write("Voice settings opened")
if st.session_state.get("settings_open"):
    st.write("Settings opened")
st.session_state["runs"] = st.session_state.get("runs", 0) + 1
st.write("Runs: " + str(st.session_state["runs"]))
if st.button("Restore voice"):
    st.session_state["speech_synthesis_select_minimax-tts"] = "minimax:a"
def native_select(label, options, default_value, key, **kwargs):
    return st.selectbox(label, options, key=key, **kwargs)
picked = render_voice_select(
    [VoiceOption("minimax:a", "Voice A", kind="system"),
     VoiceOption("minimax:b", "Voice B", kind="voice_cloning")],
    "minimax-tts", "minimax:a", script_language="", ui_language="en",
    translate=str, stable_selectbox=native_select, localized_key=str,
)
st.write("Picked: " + picked)
''', encoding="utf-8")
    url = f"http://127.0.0.1:{port}"
    with (tmp_path / "streamlit.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", str(app),
             "--server.headless=true", "--server.address=127.0.0.1",
             f"--server.port={port}", "--browser.gatherUsageStats=false"],
            cwd=tmp_path, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with urlopen(url + "/_stcore/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except (URLError, TimeoutError):
                    time.sleep(0.2)
            else:
                log.seek(0)
                pytest.fail("Streamlit startup failed: " + log.read())
            page = browser.new_page()
            try:
                page.goto(url)
                select = page.get_by_role("combobox", name="Material source")
                expect(select).to_have_value("a", timeout=20000)
                select.click()
                select.locator('option[value="b"]').click()
                expect(page.get_by_text("Selected: b", exact=True)).to_be_visible()
                voice_select = page.get_by_role("combobox", name="Voice provider")
                expect(voice_select).to_have_value("a")
                voice_select.click()
                voice_select.locator('option[value="b"]').click()
                expect(page.get_by_text("Voice: b", exact=True)).to_be_visible()
                expect(select).to_have_value("b")
                page.get_by_role("button", name="Configure B", exact=True).click()
                expect(select.locator("selectedcontent")).to_have_text("Pixabay Configured")
                expect(select).to_have_value("b")
                page.get_by_role("button", name="Configure provider").click()
                expect(page.get_by_text("Settings opened", exact=True)).to_be_visible()
                page.get_by_role("button", name="Configure voice").click()
                expect(page.get_by_text("Voice settings opened", exact=True)).to_be_visible()
                expect(select).to_have_value("b")
                expect(voice_select).to_have_value("b")
                picker = page.locator(".voice-trigger")
                runs = page.get_by_text(re.compile(r"^Runs: \d+$"))
                before = runs.inner_text()
                picker.click()
                page.locator(".voice-search").fill("Voice B")
                page.locator(".voice-group-filter").select_option("voice_cloning")
                expect(page.locator(".voice-option")).to_have_count(1)
                expect(runs).to_have_text(before)
                page.locator(".voice-option").click()
                expect(page.get_by_text("Picked: minimax:b", exact=True)).to_be_visible()
                picker.click()
                page.locator(".voice-custom-input").fill("custom:Male-name")
                page.locator(".voice-custom-submit").click()
                expect(page.get_by_text("Picked: minimax:custom:Male-name", exact=True)).to_be_visible()
                page.get_by_role("button", name="Restore voice", exact=True).click()
                expect(page.get_by_text("Picked: minimax:a", exact=True)).to_be_visible()
                picker.click()
                page.locator(".voice-native").click()
                expect(page.get_by_role("combobox", name="Voice Picker Label")).to_be_visible()
                expect(page.get_by_text("Picked: minimax:a", exact=True)).to_be_visible()
                page.get_by_role("button", name="Voice Enhanced Picker").click()
                expect(picker).to_be_visible()
                expect(page.get_by_text("Picked: minimax:a", exact=True)).to_be_visible()
                # 两个控件在页面处理 rerun 前均已发送事件，两个选择都必须保留。
                page.evaluate("""() => {
                    for (const [id, value] of [["source_control", "local"], ["voice_control", "a"]]) {
                        const control = document.getElementById(id);
                        control.value = value;
                        control.dispatchEvent(new Event("change", {bubbles: true}));
                    }
                }""")
                expect(page.get_by_text("Selected: local", exact=True)).to_be_visible()
                expect(page.get_by_text("Voice: a", exact=True)).to_be_visible()

                # 用同一个真实应用验证 WebKit 兼容分支在连续重绘后仍只有一个按钮。
                page.add_init_script("""
                    const supports = CSS.supports.bind(CSS);
                    CSS.supports = (...args) => args[1] !== 'base-select' && supports(...args);
                """)
                page.reload()
                expect(select).to_have_text("Pexels", timeout=20000)
                for name, value in [("Pixabay", "b"), ("Pexels", "a")]:
                    select.click()
                    page.get_by_role("option", name=name).click()
                    expect(page.get_by_text("Selected: " + value, exact=True)).to_be_visible()
                    expect(select).to_have_count(1)
                    expect(select).to_have_text(name)
            finally:
                page.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_flat_font_picker_descriptions_disabled_and_rerender(page):
    select = page.locator("select")
    page.evaluate("""data.label='字幕字体'; data.settingsLabel=''; data.selectionNote='';
        data.groups=[{label:'', options:[
            {value:'a.ttf',label:'示例 · 常规',description:'a.ttf'},
            {value:'nested/b.ttf',label:'示例 · 常规',description:'nested/b.ttf'}
        ]}]; data.value='a.ttf'; draw()""")
    expect(page.locator("optgroup")).to_have_count(0)
    expect(select.locator(":scope > option")).to_have_count(2)
    expect(page.locator("selectedcontent .mpt-grouped-select__option-label")).to_have_text("示例 · 常规")
    expect(page.locator("selectedcontent .mpt-grouped-select__option-description")).to_have_text("a.ttf")
    assert select.evaluate("s => getComputedStyle(s).height") == "56px"
    select.click()
    page.locator('option[value="nested/b.ttf"]').click()
    expect(select).to_have_value("nested/b.ttf")
    assert page.evaluate("events") == [["selected", "nested/b.ttf"]]
    page.evaluate("data.value='nested/b.ttf'; data.disabled=true; draw()")
    expect(select).to_be_disabled()
    page.evaluate("""const s=root.querySelector('select'); s.value='a.ttf';
        s.dispatchEvent(new Event('change',{bubbles:true}))""")
    expect(select).to_have_value("nested/b.ttf")
    assert page.evaluate("events") == [["selected", "nested/b.ttf"]]
    page.evaluate("""data.disabled=false; data.groups[0].options[1].label='Example · Regular';
        draw()""")
    expect(select).to_be_enabled()
    expect(select.locator(":scope > option")).to_have_count(2)
    expect(select).to_have_value("nested/b.ttf")
    expect(page.locator("selectedcontent .mpt-grouped-select__option-description")).to_have_text("nested/b.ttf")
    page.evaluate("""const original=CSS.supports.bind(CSS);
        CSS.supports=(...args)=>args[0]==='appearance' && args[1]==='base-select'
            ? false : original(...args); draw()""")
    expect(page.locator('option[value="nested/b.ttf"]')).to_have_text("Example · Regular · nested/b.ttf")
    expect(select).to_have_value("nested/b.ttf")
    select.select_option("a.ttf")
    assert page.evaluate("events.at(-1)") == ["selected", "a.ttf"]


def test_popover_picker_without_base_select(page):
    """模拟桌面 WebKit 缺少 base-select，确认配置状态与模型详情仍分栏显示。"""
    page.evaluate("""const original = CSS.supports.bind(CSS);
        CSS.supports = (...args) => args[1] !== 'base-select' && original(...args);
        data.groups[0].options[0].description = 'kimi-k3';
        data.value = 'a'; draw(); draw()""")
    trigger = page.get_by_role("combobox", name="素材来源")
    expect(trigger).to_have_attribute("aria-describedby", "source_status")
    expect(trigger).to_have_css("height", "56px")
    expect(trigger.locator(".mpt-grouped-select__option-description")).to_have_text("kimi-k3")
    expect(trigger.locator(".mpt-grouped-select__option-status")).to_have_css("color", "rgb(35, 120, 73)")
    trigger.click()
    menu = page.get_by_role("listbox")
    expect(menu).to_be_visible()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    expect(menu.get_by_role("group")).to_have_count(3)
    expect(menu.get_by_role("option", selected=True)).to_contain_text("Pexels")
    expect(menu.locator(".mpt-grouped-select__option-status")).to_have_count(2)
    menu.get_by_text("Pixabay").click()
    expect(menu).to_be_hidden()
    expect(trigger).to_have_text("Pixabay")
    expect(trigger).to_have_css("height", "40px")
    page.evaluate("data.value='b'; draw()")
    trigger.press("Space")
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(trigger).to_have_text("Pixabay")
    trigger.click()
    expect(trigger).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(trigger).to_contain_text("Seedance")
    page.evaluate("data.value='c'; data.groups[1].options[0].status=''; draw()")
    expect(trigger).to_have_text("Seedance")
    trigger.press("p")
    expect(trigger).to_contain_text("Pexels")
    trigger.click()
    expect(menu).to_be_visible()
    page.get_by_role("button", name="配置服务商").click()
    expect(menu).to_be_hidden()
    page.evaluate("data.disabled=true; draw()")
    expect(trigger).to_be_disabled()
    assert page.evaluate("events") == [
        ["selected", "b"], ["selected", "c"], ["selected", "a"], ["settings", True],
    ]
