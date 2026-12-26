import pytest

from app.providers.tts.voices import describe_voices
from webui.features.audio.voice_metadata import (
    prioritize_voices,
    visible_voice_options,
    voice_display_labels,
)


@pytest.mark.parametrize("provider,value,label,locale,gender,model,detail", [
    ("azure-tts-v1", "zh-CN-XiaoxiaoNeural-Female", "Xiaoxiao", "zh-CN", "Female", "", ""),
    ("azure-tts-v1", "zh-CN-liaoning-XiaobeiNeural-Female", "liaoning-Xiaobei", "zh-CN", "Female", "", ""),
    ("azure-tts-v1", "iu-Cans-CA-SiqiniqNeural-Female", "Siqiniq", "iu-Cans-CA", "Female", "", ""),
    ("azure-tts-v2", "en-US-AvaMultilingualNeural-V2-Female", "AvaMultilingual", "en-US", "Female", "", ""),
    ("siliconflow", "siliconflow:FunAudioLLM/CosyVoice2-0.5B:alex-Male", "alex", "", "Male", "FunAudioLLM/CosyVoice2-0.5B", ""),
    ("gemini-tts", "gemini:Callirrhoe-Easy-going", "Callirrhoe", "", "", "", "Easy-going"),
    ("mimo-tts", "mimo:冰糖-Female", "冰糖", "", "Female", "", ""),
    ("minimax-tts", "minimax:Brand-Male-Narrator:custom", "Brand-Male-Narrator:custom", "", "", "", ""),
    ("elevenlabs", "elevenlabs:opaque-id:Name: Female narrator", "Name: Female narrator", "", "", "", ""),
    ("fish_audio", "fish_audio:id:Name: Female-Male", "Name: Female-Male", "", "", "", ""),
    ("voxcpm", "voxcpm:Brand-Female-Narrator", "Brand-Female-Narrator", "", "", "", ""),
    ("aniwaffle", "aniwaffle:voice_1:Name: Female-Male", "Name: Female-Male", "", "", "", ""),
    ("chatterbox", "chatterbox:Custom-Male-Voice", "Custom-Male-Voice", "", "", "", ""),
    ("kokoro", "kokoro:af_heart", "af_heart", "", "", "", ""),
    ("useapi-kling", "useapi-kling:voice_1:Name: Female-Male", "Name: Female-Male", "", "", "", ""),
    ("useapi-vids", "useapi-vids:Lani-Easy-going", "Lani", "", "", "", "Easy-going"),
    ("useapi-vids", "useapi-vids:Holt", "Holt", "", "", "", ""),
    ("useapi-minimax", "useapi-minimax:voice_1:Deep Storyteller (English)-Male", "Deep Storyteller (English)", "", "Male", "", ""),
    ("useapi-minimax", "useapi-minimax:voice_1:Name: Calm-Narrator", "Name: Calm-Narrator", "", "", "", ""),
    ("useapi-mureka", "useapi-mureka:12345:Sarah-Female (en)", "Sarah-Female (en)", "", "", "", ""),
])
def test_provider_contract_preserves_identity(provider, value, label, locale, gender, model, detail):
    option, = describe_voices(provider, [value], gemini_styles={"Callirrhoe": "Easy-going"})
    assert (option.value, option.label, option.locale, option.gender, option.model, option.detail) == (
        value, label, locale, gender, model, detail,
    )


@pytest.mark.parametrize("provider,value", [
    ("azure-tts-v1", "unknown-Voice-Male"),
    ("siliconflow", "siliconflow:future:voice-with-dash-Male"),
    ("gemini-tts", "gemini:Charon-Male"),
    ("elevenlabs", "elevenlabs:opaque-id"),
    ("aniwaffle", "aniwaffle:voice_1"),
    ("mimo-tts", "mimo:future:voice"),
    ("useapi-kling", "useapi-kling:voice_1"),
    ("useapi-minimax", "useapi-minimax:voice_1"),
    ("useapi-mureka", "useapi-mureka:12345"),
])
def test_unrecognized_formats_are_not_guessed(provider, value):
    option, = describe_voices(provider, [value])
    assert option.value == option.label == value
    assert not option.gender and not option.locale and not option.model and not option.detail


def test_minimax_kind_and_duplicate_display_labels_keep_exact_ids():
    a, b = "minimax:id-a", "minimax:id-b"
    options = describe_voices(
        "minimax-tts", [a, b, a, "", None],
        minimax_labels={a: "Voice", b: "Voice"},
        minimax_types={a: "system", b: "system"},
    )
    labels = voice_display_labels(options, str)
    assert list(labels) == [a, b]
    assert len(set(labels.values())) == 2
    assert a in labels[a] and b in labels[b]
    assert options[0].kind == "system"


def test_script_locale_ordering_and_filter_never_replaces_current_voice():
    ids = ["en-US-GuyNeural-Male", "zh-TW-YunJheNeural-Male", "zh-CN-XiaoxiaoNeural-Female"]
    options = describe_voices("azure-tts-v1", ids)
    ordered = prioritize_voices(options, "zh-CN", "en")
    assert [option.value for option in ordered] == [ids[2], ids[1], ids[0]]
    visible, count, outside = visible_voice_options(ordered, "zh-CN", "Female", ids[0])
    assert [option.value for option in visible] == [ids[0], ids[2]]
    assert (count, outside) == (1, True)
    visible, count, outside = visible_voice_options(ordered, "zh-CN", "Male", ids[0])
    assert [option.value for option in visible] == [ids[0]]
    assert (count, outside) == (0, True)


def test_unknown_metadata_does_not_get_assigned_a_locale_or_gender():
    options = describe_voices("kokoro", ["kokoro:af_heart", "kokoro:af_heart", "kokoro:custom-Female-voice"])
    assert [option.value for option in options] == ["kokoro:af_heart", "kokoro:custom-Female-voice"]
    assert all(not option.locale and not option.gender for option in options)
    assert prioritize_voices(options, "zh-CN", "en") == options


def test_duplicate_label_collision_is_stable_across_reordering():
    values = ["elevenlabs:a:Same", "elevenlabs:b:Same",
              "elevenlabs:c:Same (elevenlabs:a:Same)"]
    options = describe_voices("elevenlabs", values)
    first = voice_display_labels(options, str)
    second = voice_display_labels(list(reversed(options)), str)
    assert first == second
    assert len(set(first.values())) == 3
    assert first[values[2]] == "Same (elevenlabs:a:Same)"


def test_fish_builtin_gender_is_explicit_but_custom_name_is_opaque():
    builtin = "fish_audio:2324c907b9a94c64ab4afb941e5b3408:Clear Female-Female"
    custom = "fish_audio:custom:Clear Female-Female"
    a, b = describe_voices("fish_audio", [builtin, custom])
    assert a.gender == "Female" and a.label == "Clear Female"
    assert not b.gender and b.label == "Clear Female-Female"
    assert [a.value, b.value] == [builtin, custom]
