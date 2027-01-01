import ast
import json
import re
import unittest
from pathlib import Path

from app.models.llm_provider import get_llm_provider
from app.utils import utils


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"
I18N_DIR = ROOT_DIR / "webui" / "i18n"
LLM_PROVIDER_TIPS_PREFIX = "llm_provider_tips."
TTS_PROVIDER_TIPS_PREFIX = "tts_provider_tips."
SECONDARY_LOCALES = ("az", "ca", "de", "es", "fr", "id", "it", "ko", "pt", "ru", "tr", "vi")
PROVIDER_TIPS_PREFIXES = (
    LLM_PROVIDER_TIPS_PREFIX,
    TTS_PROVIDER_TIPS_PREFIX,
)
# 合作 Provider 的品牌名和长说明只维护中英文。次要 locale 统一回退英文，
# 避免把完全相同的品牌名复制十份，也避免长说明后续只更新部分语言。
ENGLISH_FALLBACK_KEYS = frozenset(
    {
        "Studio Router Video Billing Notice",
        "Material Billing Notice Uploaded Audio",
        "Provider Search",
        "Restore Material Provider Unavailable",
        "Restore TTS Provider Unavailable",
        "Task Previous Page",
        "LLM Batch Backend Notice",
        "Main LLM Label",
        "Voice Picker Label",
        "Voice Search",
        "Voice All Languages",
        "Voice All Models",
        "Voice All Types",
        "Voice All Genders",
        "Voice No Matches",
        "Voice Reset Filters",
        "Voice Native Picker",
        "Voice Enhanced Picker",
        "Voice Picker Assets Unavailable",
        "Voice Custom ID",
        "Voice Use Custom ID",
        "Voice Picker Help",
        "Voice Filters",
        "Voice Locale Filter",
        "Voice Model Filter",
        "Voice Type Filter",
        "Voice Gender Filter",
        "Voice Filter All",
        "Voice Matching Count",
        "Voice Selection Outside Filter",
        "Voice Type System",
        "Voice Type Cloning",
        "Voice Type Generation",
        "Voice Locale zh-CN",
        "Voice Locale zh-HK",
        "Voice Locale zh-TW",
        "Voice Locale en-US",
        "Voice Locale en-GB",
        "Voice Locale ja-JP",
        "Voice Locale ko-KR",
        "Voice Locale de-DE",
        "Voice Locale fr-FR",
        "Voice Locale es-ES",
        "Voice Locale vi-VN",
        "Voice Locale ru-RU",
        "Voice Locale pt-BR",
        "Voice Locale pt-PT",
        "Voice Locale it-IT",
        "Voice Locale id-ID",
        "Voice Locale th-TH",
        "Voice Locale tr-TR",
        "Voice Locale ca-ES",
        "Configure ElevenLabs",
        "TTS No Key Required",
        "TTS Cloud Providers",
        "TTS Self Hosted",
        "Preview Generated Video",
        "Generated Video Item",
        "Task Next Page",
        "Task Page Summary",
        "Task Delete Confirmation",
        "Refresh Voice Catalog",
        "ElevenLabs Voice Catalog Unavailable",
        "Provider Filter",
        "Provider All",
        "Provider Configured",
        "Provider In Use",
        "Provider No Results",
        "Provider Selection Outside Filter",
        "Provider Official",
        "Provider Account",
        "Provider Gateway",
        "Provider Local",
        "Provider Others",
        "Provider Setup Guide",
        "Provider Make Active",
        "Provider Configure First",
        "Provider Field API Token",
        "Provider Field Resolution",
        "Claude CLI Not Installed",
        "Claude CLI Unverified",
        "Aigei",
        "Aigei API Key",
        "Aigei API Key Link",
        "Aigei Asset Library Link",
        "Aigei Billing Notice",
        "Aigei Material Concurrency Help",
        "Aigei Request ID",
        "Aigei Video Keywords",
        "Aigei Video Keywords Help",
        "Aigei Current Keywords Are English",
        "Aigei Regenerate Chinese Keywords",
        "Confirm Aigei Charge",
        "Confirm Aigei Charge Required",
        "aigei.aspect_mismatch",
        "aigei.sideways_content",
        "aigei.balance",
        "aigei.blocked",
        "aigei.charge_changed",
        "aigei.file_failed",
        "aigei.invalid_key",
        "aigei.key_required",
        "aigei.link_failed",
        "aigei.no_matches",
        "aigei.quota",
        "aigei.rate_limit",
        "aigei.search_failed",
        "Generation Waiting In Queue",
        "Generation Preparing",
        "Generation Writing Script",
        "Generation Preparing Terms",
        "Generation Preparing Audio",
        "Generation Preparing Subtitles",
        "Generation Preparing Materials",
        "Generation Submitting",
        "Generation Checking",
        "Generation Remote Queued",
        "Generation Remote Running",
        "Generation Remote Completed",
        "Generation Downloading",
        "Generation Verifying",
        "Generation Rendering",
        "Generation Elapsed",
        "Generation Long Wait Hint",
        "Generation Poll Retry Hint",
        "Generation Last Checked",
        "Generation Downloaded",
        "Generation Remote Task",
        "Generation Copy Remote ID",
        "Generation Remote ID Copied",
        "Generation Remote ID Copy Failed",
        "Generation Existing Task Hint",
        "Generation Status Unavailable",
        "Generation Task Unavailable",
        "Generation Untracked Worker Hint",
        "Stop Tracking Generation",
        "Diagnostic Logging",
        "Diagnostic Logging Help",
        "Log Level",
        "Trace API Requests",
        "Trace API Requests Help",
        "Apply Logging Settings",
        "Logging Settings Applied",
        "AI Video Quote Required",
        "AI Video Quote Retained For Retry",
        "AI Video Quote Estimate Incomplete",
        "AI Video Quote Summary",
        "AI Video Quote Summary Singular",
        "AI Video Model",
        "AI Video Model Reference Price",
        "AI Video Model List Load Failed",
        "AI Video Duration Basis Actual",
        "AI Video Duration Basis Estimated",
        "AI Video Material Coverage",
        "AI Video Scene Count",
        "Confirm AI Video Charge",
        "Confirm AI Video Charge Help",
        "Confirm AI Video Charge Required",
        "Custom API Endpoint",
        "API Platform",
        "llm_provider_endpoint_selector.moonshot",
        "llm_provider_endpoint_selector_help.moonshot",
        "llm_provider_endpoint.moonshot.china",
        "llm_provider_endpoint.moonshot.global",
        "llm_provider_authentication_error.moonshot",
        "Local LLM Script Generation",
        "llm_provider_label.apimart",
        "llm_provider_label.openrouter",
        "llm_provider_label.api_route",
        "llm_provider_label.fluxionai",
        "llm_provider_label.cheaperinference",
        "llm_provider_label.requesty",
        "llm_provider_label.futureinfra",
        "llm_provider_label.opper",
        "llm_provider_label.onomeo",
        "llm_provider_label.empiriolabs",
        "llm_provider_label.runcrate",
        "llm_provider_label.cloudgpu",
        "llm_provider_label.cheapaimodel",
        "llm_provider_label.uberllm",
        "llm_provider_label.atmorouter",
        "llm_provider_label.teamorouter",
        "llm_provider_label.trustedrouter",
        "llm_provider_label.llmtr",
        "llm_provider_label.worldrouter",
        "llm_provider_label.impact_relay",
        "llm_provider_label.brocoding",
        "llm_provider_label.inference_net",
        "llm_provider_label.airub",
        "llm_provider_label.bf16",
        "llm_provider_label.kunavo",
        "llm_provider_label.ruapi",
        "llm_provider_label.infer",
        "llm_provider_label.fluence",
        "llm_provider_label.atlara",
        "llm_provider_label.hopscotch",
        "llm_provider_label.beatapi",
        "llm_provider_label.droprouter",
        "llm_provider_label.llmhub",
        "llm_provider_label.sidehop",
        "llm_provider_label.gutsverse",
        "llm_provider_label.aigrow",
        "llm_provider_label.bullmodel",
        "llm_provider_label.scenepond",
        "llm_provider_label.haryai",
        "llm_provider_label.rapid_mlx",
        "llm_provider_label.dory2_metal",
        "llm_provider_label.xindu",
        "llm_provider_label.ainestra",
        "llm_provider_label.voight",
        "llm_provider_label.flatkey",
        "llm_provider_label.builditomi",
        "llm_provider_label.scrokroad",
        "llm_provider_label.wafer",
        "llm_provider_label.aiapi_network",
        "llm_provider_label.quicksilverpro",
        "llm_provider_label.shengsuanyun",
        "llm_provider_label.infistar",
        "llm_provider_label.apinebula",
        "llm_provider_label.apixo",
        "llm_provider_label.jalapeno",
        "llm_provider_label.modelflare",
        "llm_provider_label.hiapi",
        "llm_provider_label.hotapi",
        "llm_provider_label.88api",
        "llm_provider_label.a6api",
        "HiAPI AI Video",
        "HiAPI Video API Key",
        "HiAPI Video Key Help",
        "HiAPI Video Model",
        "HiAPI Video Specification",
        "Confirm HiAPI Charge",
        "Confirm HiAPI Charge Required",
        "HiAPI video generation requires an API key",
        "Unsupported HiAPI text-to-video model",
        "HotAPI Video API Key",
        "HotAPI Video Key Help",
        "HotAPI Video Model",
        "HotAPI Video Specification",
        "HotAPI Video Billing Notice",
        "HotAPI Video Billing Estimate",
        "Confirm HotAPI Charge",
        "Confirm HotAPI Charge Required",
        "HotAPI video generation requires an API key",
        "Unsupported HotAPI text-to-video model",
        "Yir AI Video",
        "Pixel Router AI Video",
        "MartLLM AI Video",
        "Yir API Key",
        "Pixel Router API Key",
        "MartLLM API Key",
        "Yir API Key Help",
        "Pixel Router API Key Help",
        "MartLLM API Key Help",
        "Yir Video Model",
        "Pixel Router Video Model",
        "MartLLM Video Model",
        "Yir Video Specification",
        "Pixel Router Video Specification",
        "MartLLM Video Specification",
        "Yir Video Billing Notice",
        "Pixel Router Video Billing Notice",
        "MartLLM Video Billing Notice",
        "Confirm Yir Charge",
        "Confirm Pixel Router Charge",
        "Confirm MartLLM Charge",
        "Confirm Yir Charge Required",
        "Confirm Pixel Router Charge Required",
        "Confirm MartLLM Charge Required",
        "Yir video generation requires an API key",
        "Pixel Router video generation requires an API key",
        "MartLLM video generation requires an API key",
        "Unsupported Yir text-to-video model",
        "Unsupported Pixel Router text-to-video model",
        "Unsupported MartLLM text-to-video model",
        "MartLLM per-clip limit must be a positive number of USD",
        "ImagineArt AI Video",
        "ImagineArt API Key",
        "ImagineArt API Key Help",
        "ImagineArt Video Model",
        "ImagineArt Video Specification",
        "ImagineArt Video Billing Notice",
        "Confirm ImagineArt Charge",
        "Confirm ImagineArt Charge Required",
        "ImagineArt video generation requires an API key",
        "Unsupported ImagineArt text-to-video model",
        "loopling API Key",
        "loopling API Key Help",
        "loopling Video Model",
        "loopling Video Specification",
        "loopling Billing Notice",
        "loopling Billing Notice Without Script",
        "Confirm loopling Charge",
        "Confirm loopling Charge Help",
        "Confirm loopling Charge Required",
        "loopling video generation requires an API key",
        "Unsupported loopling text-to-video model",
        "BeatAPI AI Video",
        "BeatAPI Video API Key",
        "BeatAPI API Key Help",
        "BeatAPI Video Model",
        "BeatAPI Video Specification",
        "BeatAPI Video Billing Notice",
        "Confirm BeatAPI Charge",
        "Confirm BeatAPI Charge Required",
        "BeatAPI video generation requires an API key",
        "Unsupported BeatAPI text-to-video model",
        "lxmone.xyz API Key",
        "lxmone.xyz API Key Help",
        "lxmone.xyz Video Model",
        "lxmone.xyz Video Specification",
        "lxmone.xyz Billing Notice",
        "lxmone.xyz Billing Notice Without Script",
        "Confirm lxmone.xyz Charge",
        "Confirm lxmone.xyz Charge Help",
        "Confirm lxmone.xyz Charge Required",
        "lxmone.xyz video generation requires an API key",
        "Unsupported lxmone.xyz text-to-video model",
        "lxmone.xyz base URL must be a valid HTTPS URL without embedded credentials",
        "Square",
        "llm_provider_label.modelgo",
        "Jalapeno Cloud AI Video",
        "Jalapeno Cloud Video Help",
        "Jalapeno Cloud Video API Key",
        "Jalapeno Cloud Video Key Help",
        "Jalapeno Cloud Video Key Reused",
        "Jalapeno Cloud Video Model",
        "Jalapeno Cloud Video Base URL",
        "Jalapeno Cloud Video Base URL Help",
        "Jalapeno Cloud Video Invalid Base URL",
        "Jalapeno Cloud Video Resolution",
        "Jalapeno Cloud Video Specification",
        "Jalapeno Cloud Video Billing Notice",
        "Jalapeno Cloud Minimum Clip Duration",
        "Confirm Jalapeno Cloud Charge",
        "Confirm Jalapeno Cloud Charge Required",
        "llm_provider_label.muse_spark",
        "kimi_code.oauth.login",
        "kimi_code.oauth.pending",
        "kimi_code.oauth.open_page",
        "kimi_code.oauth.success",
        "kimi_code.oauth.authorized",
        "kimi_code.oauth.disconnect",
        "kimi_code.oauth.expired",
        "kimi_code.oauth.denied",
        "kimi_code.oauth.reauth",
        "kimi_code.oauth.region_mismatch",
        "kimi_code.oauth.network_error",
        "kimi_code.oauth.poll_retry",
        "kimi_code.oauth.changed",
        "LoomLoom Poll Retry Pending",
        "LoomLoom Poll Retry Warning",
        "Resume LoomLoom Status Check",
        "Refresh AI Video Models",
        "Retry AI Video Quote",
        "LoomLoom Quote Summary Singular",
        "LoomLoom Video Terms Reuse Help",
        "Metaso MiniMax H3",
        "Metaso MiniMax H3 Help",
        "Metaso MiniMax API Key",
        "Metaso MiniMax API Key Help",
        "Metaso MiniMax Base URL",
        "Metaso MiniMax Resolution",
        "Metaso MiniMax Resolution Help",
        "Metaso MiniMax Invalid Resolution",
        "Select Metaso MiniMax Resolution",
        "Please Enter the Metaso MiniMax API Key",
        "Metaso MiniMax Billing Notice",
        "Metaso MiniMax Billing Notice Uploaded Audio",
        "Metaso MiniMax Billing Notice Without Script",
        "Confirm Metaso MiniMax Charge",
        "Confirm Metaso MiniMax Charge Help",
        "Confirm Metaso MiniMax Charge Required",
        "MuAPI AI Video",
        "MuAPI AI Video Help",
        "MuAPI API Key",
        "MuAPI API Key Help",
        "MuAPI Base URL",
        "MuAPI Base URL Help",
        "MuAPI Video Endpoint",
        "MuAPI Video Endpoint Help",
        "MuAPI Resolution",
        "MuAPI Resolution Help",
        "Please Enter the MuAPI API Key",
        "MuAPI Billing Notice",
        "MuAPI Billing Notice Without Script",
        "Confirm MuAPI Charge",
        "Confirm MuAPI Charge Help",
        "Confirm MuAPI Charge Required",
        "useapi.net AI Video Help",
        "useapi.net API Token",
        "useapi.net API Token Help",
        "useapi.net Video Model",
        "useapi.net Video Model Help",
        "Please Enter the useapi.net API Token",
        "useapi.net Billing Notice",
        "useapi.net Billing Notice Without Script",
        "Confirm useapi.net Charge",
        "Confirm useapi.net Charge Help",
        "Confirm useapi.net Charge Required",
        "useapi.net Nano Banana Images",
        "useapi.net Nano Banana Images Help",
        "useapi.net Image Model",
        "useapi.net Image Model Help",
        "ClipCloud AI Images",
        "ClipCloud AI Images Help",
        "ClipCloud API Key",
        "ClipCloud API Key Help",
        "ClipCloud Style",
        "ClipCloud Style Help",
        "ClipCloud Style Auto",
        "Unsupported ClipCloud Style",
        "ClipCloud Paid Balance",
        "ClipCloud Price",
        "ClipCloud Price Changed",
        "ClipCloud Price Unknown",
        "ClipCloud Free Images Left",
        "ClipCloud Billing Notice",
        "ClipCloud Billing Notice Without Script",
        "Confirm ClipCloud Charge",
        "Confirm ClipCloud Charge Help",
        "Confirm ClipCloud Charge Required",
        "Please Enter a ClipCloud Key",
        "useapi_model_label.veo-3.1-lite-low-priority",
        "useapi_model_label.veo-3.1-fast",
        "useapi_model_label.veo-3.1-quality",
        "useapi_model_label.omni-flash",
        "useapi.net Resolution",
        "useapi.net Resolution Help",
        "useapi.net Upscale",
        "useapi.net Upscale None",
        "useapi.net Upscale Help",
        "Modelflare AI Video",
        "Modelflare Video Key Help",
        "Modelflare Video API Key",
        "Modelflare Video Base URL",
        "Modelflare Video Model",
        "Modelflare Video Specification",
        "Modelflare Video Billing Notice",
        "Confirm Modelflare Charge",
        "Confirm Modelflare Charge Required",
        "Infistar AI Video",
        "Infistar AI Video Help",
        "Infistar Video Key Help",
        "Infistar Video Model",
        "Infistar Video Specification",
        "Infistar Video Invalid Model",
        "Infistar Video Billing Notice",
        "Confirm Infistar Charge",
        "Please Enter the Infistar API Key",
        "Confirm Infistar Charge Required",
        "Infistar MiniMax Landscape Help",
        "Infistar Video API Key",
        "Infistar Video Base URL",
        "Script Generation Method",
        "Script Generation Method Help",
        "Video Script Generation Failed",
        "Video Keywords Generation Failed",
        "Shengsuan Cloud AI Video",
        "Shengsuan Cloud AI Video Help",
        "Shengsuan Cloud API Key",
        "Shengsuan Cloud API Key Help",
        "Shengsuan Cloud API Key Link",
        "Shengsuan Cloud API Key Placeholder",
        "Shengsuan Cloud API Key Required",
        "Shengsuan Cloud API Key Reused",
        "Shengsuan Cloud Batch Script Generation",
        "Selected AI Video Model Unavailable",
        "Selected AI Video Ratio Unavailable",
        "Stop Tracking LoomLoom Run",
        "Stop Tracking LoomLoom Run Help",
        "Unavailable AI Video Model",
        "VoxCPM Speed Not Supported",
        "Gemini TTS Speed Not Supported",
        "MiMo TTS Speed Not Supported",
        "VoxCPM Reference Audio",
        "VoxCPM Reference Audio Help",
        "VoxCPM Reference Audio Notice",
        "VoxCPM Reference Audio Empty",
        "VoxCPM Reference Audio Upload Too Large",
        "Validating VoxCPM Reference Audio",
        "VoxCPM Reference Audio Invalid",
        "VoxCPM High Fidelity Delivery",
        "VoxCPM High Fidelity Delivery Help",
        "VoxCPM Separate Prompt Audio",
        "VoxCPM Separate Prompt Audio Help",
        "VoxCPM Prompt Audio",
        "VoxCPM Prompt Audio Help",
        "VoxCPM Prompt Text",
        "VoxCPM Prompt Text Help",
        "Transcribe VoxCPM Prompt Audio",
        "Transcribe VoxCPM Prompt Audio Help",
        "Transcribing VoxCPM Prompt Audio",
        "VoxCPM Prompt Audio Transcribed",
        "VoxCPM Prompt Audio Transcription Failed",
        "VoxCPM Prompt Transcript Review",
        "VoxCPM Prompt Audio Empty",
        "VoxCPM Prompt Audio Upload Too Large",
        "Validating VoxCPM Prompt Audio",
        "VoxCPM Prompt Text Required",
        "VoxCPM Prompt Pair Required",
        "VoxCPM Prompt Invalid",
        "None (Animation)",
        # useapi.net voice-over and background music.
        "useapi.net Background Music",
        "useapi.net Background Music Help",
        "Configure useapi.net",
        "useapi.net Music Prompt",
        "useapi.net Music Prompt Help",
        "useapi.net Music Model",
        "useapi_music_credits.flowmusic",
        "useapi_music_credits.acemusic",
        "useapi_music_credits.mureka",
        "useapi_music_credits.minimax",
        "useapi_music_credits.tempolor",
        "useapi.net Music Prompt Shortened",
        "useapi.net Music Prompt Too Long",
        "useapi.net Music Multiple Videos Warning",
        "Test useapi.net Music Connection",
        "useapi.net Music Connection Test Succeeded",
        "useapi.net Music Connection Test Failed",
        "useapi.net Music Token Required",
        "useapi.net Music Model Unavailable Option",
        "useapi.net Music Model Unavailable",
        "Confirm useapi.net Music Charge",
        "Confirm useapi.net Music Charge Help",
        "Confirm useapi.net Music Charge Required",
        "Confirm useapi.net Voice Charge",
        "Confirm useapi.net Voice Charge Help",
        "Confirm useapi.net Voice Charge Required",
        "useapi.net BGM Fallback Warning",
        "useapi.net Voice Token Required",
        "Kling Voices Unavailable",
        "Kling Voice Emotion",
        "Kling Voice Emotion Default",
        "Google Vids Speed Not Supported",
        "Mureka Speed Not Supported",
        "Aniwaffle API Key",
        "Aniwaffle Model",
        "Aniwaffle Speed Not Supported",
        "Aniwaffle Voices Unavailable",
        "useapi.net MiniMax Voices Unavailable",
        "useapi.net Mureka Voices Unavailable",
    }
)
FORMAT_PLACEHOLDER_PATTERN = re.compile(r"(?<!\{)\{([a-zA-Z_][a-zA-Z0-9_]*)\}(?!\})")
MARKDOWN_URL_PATTERN = re.compile(r"\[[^\]]+\]\((https?://[^)]+)\)")


class _TrKeyVisitor(ast.NodeVisitor):
    def __init__(self):
        self.keys = set()

    def visit_Call(self, node):
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "tr"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            self.keys.add(node.args[0].value)
        self.generic_visit(node)


def _load_translation(locale):
    data = json.loads((I18N_DIR / f"{locale}.json").read_text(encoding="utf-8"))
    return data.get("Translation", {})


def _support_locales():
    tree = ast.parse(WEBUI_MAIN.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if any(
            isinstance(target, ast.Name) and target.id == "support_locales"
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    return None


def _duplicate_translation_keys(path):
    """返回 locale 原始文本中重复定义的键，JSON 解析只保留最后一个。"""
    duplicates = []

    def collect(pairs):
        seen = set()
        for key, _ in pairs:
            if key in seen:
                duplicates.append(key)
            seen.add(key)
        return dict(pairs)

    json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=collect)
    return duplicates


def _required_translation_keys(translations):
    """返回二级语言必须维护的 key，Provider 长说明统一回退英文。"""
    return {
        key
        for key in translations
        if key not in ENGLISH_FALLBACK_KEYS
        and not key.startswith(PROVIDER_TIPS_PREFIXES)
    }


def _format_placeholders(value):
    """提取运行时格式化变量，防止翻译遗漏或误改变量名。"""
    return set(FORMAT_PLACEHOLDER_PATTERN.findall(value))


def _markdown_urls(value):
    """提取 Markdown 链接目标，允许翻译链接文字但不允许改坏地址。"""
    return set(MARKDOWN_URL_PATTERN.findall(value))


class TestWebuiI18n(unittest.TestCase):
    def test_catalan_locale_is_discovered_and_matches_browser_variants(self):
        """语言文件自动注册；区域变体回退到 ca，但不覆盖用户已保存的选择。"""
        locales = utils.load_locales(str(I18N_DIR))
        self.assertEqual(locales["ca"]["Language"], "Català")
        for browser_locale in ("ca", "ca-ES", "ca_AD", "CA-es", "ca-ES-valencia"):
            with self.subTest(browser_locale=browser_locale):
                self.assertEqual(
                    utils.resolve_ui_language("", browser_locale, locales), "ca"
                )
        self.assertEqual(utils.resolve_ui_language("en", "ca-ES", locales), "en")
        self.assertEqual(utils.resolve_ui_language("ca", "en-US", locales), "ca")

    def test_catalan_pause_examples_use_supported_syntax(self):
        """帮助中的停顿标签必须能被解析，不能把关键字翻成不支持的语法。"""
        help_text = _load_translation("ca")["Video Script Help"]
        examples = re.findall(r"\[pausa: [^\]]+\]", help_text)
        self.assertTrue(examples)
        for example in examples:
            with self.subTest(example=example):
                self.assertTrue(utils.has_pause_tags(example))
                self.assertEqual(utils.remove_pause_tags(example).strip(), "")

    def test_saved_ui_language_takes_priority_over_browser_locale(self):
        language = utils.resolve_ui_language(
            saved_language="de",
            browser_locale="zh-CN",
            supported_languages=["zh", "en", "de"],
        )

        self.assertEqual(language, "de")

    def test_browser_locale_is_normalized_to_supported_base_language(self):
        self.assertEqual(
            utils.resolve_ui_language("", "zh-CN", ["zh", "en"]),
            "zh",
        )
        self.assertEqual(
            utils.resolve_ui_language(None, "pt_BR", ["en", "pt"]),
            "pt",
        )

    def test_unsupported_browser_locale_falls_back_to_english(self):
        language = utils.resolve_ui_language(
            saved_language="",
            browser_locale="fr-FR",
            supported_languages=["zh", "en"],
        )

        self.assertEqual(language, "en")

    def test_english_locale_covers_static_webui_labels(self):
        visitor = _TrKeyVisitor()
        for source in sorted((ROOT_DIR / "webui").rglob("*.py")):
            visitor.visit(ast.parse(source.read_text(encoding="utf-8")))

        en_keys = set(_load_translation("en"))

        from app.providers.material.registry import MATERIAL_PROVIDER_REGISTRY

        visitor.keys.update(spec.label_key for spec in MATERIAL_PROVIDER_REGISTRY if spec.label_key)
        self.assertEqual(sorted(visitor.keys - en_keys), [])

    def test_llmhub_tips_explain_default_access_and_keep_the_catalog_link(self):
        from webui.settings.llm import get_llm_provider_tips

        for locale, access in (("zh", "无需选择特殊分组"), ("en", "without a special group")):
            with self.subTest(locale=locale):
                tips = get_llm_provider_tips(
                    "llmhub",
                    locales={locale: {"Translation": _load_translation(locale)}},
                    ui_language=locale,
                )
                self.assertIn(access, tips)
                self.assertIn("qwen4-max", tips)
                self.assertIn("https://api.llmhub.com.cn/v1", tips)
                self.assertEqual(
                    _markdown_urls(tips),
                    {"https://www.llmhub.com.cn/keys", "https://www.llmhub.com.cn/pricing"},
                )

    def test_shengsuanyun_provider_tips_keep_registration_and_model_links(self):
        """合作入口和模型目录属于产品配置，避免后续改文案时误删追踪链接。"""
        expected_urls = {
            "https://www.shengsuanyun.com/?from=CH_XUQ4OTSK",
            "https://global.modelmesh.info/model",
        }

        for locale in ("zh", "en"):
            with self.subTest(locale=locale):
                tips = _load_translation(locale)["llm_provider_tips.shengsuanyun"]
                provider = get_llm_provider("shengsuanyun")
                rendered = tips.format(
                    api_key_url=provider.effective_api_key_url(),
                    default_base_url=provider.effective_default_base_url,
                    default_model=provider.default_model,
                )
                self.assertEqual(_markdown_urls(rendered), expected_urls)

    def test_metaso_api_key_label_keeps_mpt_referral_link(self):
        """秘塔 Key 获取入口必须保留 MPT 追踪参数，避免赞助转化链路失效。"""
        expected_url = "https://metaso.cn/minimax-h3/?s=MPT"

        for locale in ("zh", "en"):
            with self.subTest(locale=locale):
                label = _load_translation(locale)["Metaso MiniMax API Key"]
                self.assertEqual(_markdown_urls(label), {expected_url})

    def test_88api_setup_uses_signup_referral_link(self):
        from webui.settings.llm import get_llm_provider_tips

        for locale in ("zh", "en"):
            with self.subTest(locale=locale):
                tips = get_llm_provider_tips(
                    "88api",
                    locales={locale: {"Translation": _load_translation(locale)}},
                    ui_language=locale,
                )
                self.assertEqual(_markdown_urls(tips), {"https://88api.net/sign-up?aff=M69i"})
                self.assertIn("https://api.88api.net/v1", tips)

    def test_hiapi_help_links_keep_tracking_and_model_filters(self):
        from app.services import hiapi_video

        provider = get_llm_provider("hiapi")
        tracking = "utm_source=webui&utm_medium=sponsor&utm_campaign=moneyprinterturbo"
        for locale in ("zh", "en"):
            with self.subTest(locale=locale):
                translations = _load_translation(locale)
                tips = translations[provider.tips_key].format(
                    api_key_url=provider.api_key_url,
                    default_base_url=provider.default_base_url,
                    default_model=provider.default_model,
                    model_docs_url=provider.model_docs_url,
                )
                video_spec = translations["HiAPI Video Specification"].format(
                    seconds=4, resolution="480p", models_url=hiapi_video.MODELS_URL,
                )
                self.assertEqual(_markdown_urls(tips), {
                    f"https://hiapi.ai/en/docs?{tracking}&utm_content=llm_quickstart",
                    f"https://hiapi.ai/en/models?type=text&{tracking}&utm_content=llm_models",
                })
                self.assertEqual(_markdown_urls(video_spec), {
                    f"https://hiapi.ai/en/models?type=video&{tracking}&utm_content=video_models",
                })

    def test_useapi_token_label_keeps_mpt_referral_link(self):
        """useapi.net 的 Token 入口与 Provider 使用同一个带来源参数的地址。"""
        from app.services import useapi

        for locale in ("zh", "en"):
            with self.subTest(locale=locale):
                label = _load_translation(locale)["useapi.net API Token"]
                self.assertEqual(_markdown_urls(label), {useapi.TOKEN_URL})

    def test_secondary_locales_cover_english_locale(self):
        en_translations = _load_translation("en")
        required_en_keys = _required_translation_keys(en_translations)

        for locale in SECONDARY_LOCALES:
            with self.subTest(locale=locale):
                locale_keys = set(_load_translation(locale))
                self.assertEqual(sorted(required_en_keys - locale_keys), [])

    def test_secondary_locales_do_not_duplicate_provider_tips(self):
        # Provider 配置长说明只维护中英文，其它语言运行时回退英文。
        # 禁止复制这些 key，避免出现不会持续维护的半翻译内容。
        for locale in SECONDARY_LOCALES:
            with self.subTest(locale=locale):
                locale_keys = set(_load_translation(locale))
                duplicated_keys = sorted(
                    key for key in locale_keys if key.startswith(PROVIDER_TIPS_PREFIXES)
                )
                self.assertEqual(duplicated_keys, [])

    def test_secondary_locales_do_not_duplicate_english_fallback_keys(self):
        for locale in SECONDARY_LOCALES:
            with self.subTest(locale=locale):
                locale_keys = set(_load_translation(locale))
                self.assertEqual(sorted(ENGLISH_FALLBACK_KEYS & locale_keys), [])

    def test_secondary_locales_cover_static_webui_labels(self):
        visitor = _TrKeyVisitor()
        for source in sorted((ROOT_DIR / "webui").rglob("*.py")):
            visitor.visit(ast.parse(source.read_text(encoding="utf-8")))

        for locale in SECONDARY_LOCALES:
            with self.subTest(locale=locale):
                locale_keys = set(_load_translation(locale))
                self.assertEqual(
                    sorted(visitor.keys - locale_keys - ENGLISH_FALLBACK_KEYS),
                    [],
                )

    def test_secondary_locales_preserve_format_placeholders(self):
        en_translations = _load_translation("en")

        for locale in SECONDARY_LOCALES:
            locale_translations = _load_translation(locale)
            for key in _required_translation_keys(en_translations):
                with self.subTest(locale=locale, key=key):
                    self.assertEqual(
                        _format_placeholders(locale_translations[key]),
                        _format_placeholders(en_translations[key]),
                    )

    def test_secondary_locales_preserve_markdown_urls(self):
        en_translations = _load_translation("en")

        for locale in SECONDARY_LOCALES:
            locale_translations = _load_translation(locale)
            for key in _required_translation_keys(en_translations):
                with self.subTest(locale=locale, key=key):
                    self.assertEqual(
                        _markdown_urls(locale_translations[key]),
                        _markdown_urls(en_translations[key]),
                    )

    def test_script_language_options_include_russian_and_catalan(self):
        support_locales = _support_locales()

        self.assertIsNotNone(support_locales)
        self.assertIn("ru-RU", support_locales)
        self.assertIn("ca-ES", support_locales)

    def test_script_language_options_include_indonesian_with_builtin_voices(self):
        """印尼语必须可选且内置音色覆盖 id-ID，避免界面已翻译却无法生成印尼语视频。"""
        support_locales = _support_locales()
        self.assertIsNotNone(support_locales)
        self.assertIn("id-ID", support_locales)

        voices = json.loads(
            (ROOT_DIR / "app" / "providers" / "tts" / "azure_voices.json").read_text(
                encoding="utf-8"
            )
        )
        indonesian_voices = {
            item["name"] for item in voices if item["name"].startswith("id-ID-")
        }
        self.assertGreaterEqual(len(indonesian_voices), 2)

    def test_script_language_options_include_ukrainian_with_builtin_voices(self):
        support_locales = _support_locales()
        self.assertIsNotNone(support_locales)
        self.assertIn("uk-UA", support_locales)

        voices = json.loads(
            (ROOT_DIR / "app" / "providers" / "tts" / "azure_voices.json").read_text(
                encoding="utf-8"
            )
        )
        ukrainian_voices = {
            item["name"] for item in voices if item["name"].startswith("uk-UA-")
        }
        self.assertGreaterEqual(len(ukrainian_voices), 2)

    def test_locale_files_do_not_redefine_a_translation_key(self):
        """
        同一 JSON 对象里出现重复键时，解析只保留最后一个，前一个被静默丢弃。
        视频转场与字幕动画曾共用 "None" 键，中文转场下拉因此显示成「无动画」。
        这里直接检查原始 locale 文本，避免同类覆盖再次逃过 tr() 键覆盖测试。
        """

        for path in sorted(I18N_DIR.glob("*.json")):
            with self.subTest(locale=path.stem):
                self.assertEqual(_duplicate_translation_keys(path), [])
