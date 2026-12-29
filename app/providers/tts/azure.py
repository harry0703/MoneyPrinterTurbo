"""Edge and Azure speech protocols and their shared local voice catalog."""

import asyncio
import inspect
import json
import math
import os
import queue
import re
import tempfile
import threading
import time
from datetime import timedelta
from typing import Union
from xml.sax.saxutils import escape

import edge_tts
from edge_tts import SubMaker
from loguru import logger

from app.config import config
from app.providers.tts import audio as tts_audio
from app.providers.tts.voices import is_azure_v2_voice, parse_voice_name


_DEFAULT_EDGE_TTS_TIMEOUT_SECONDS = 30.0
# 无数据超时会被每个事件重置。只持续发送字幕边界、始终不给音频的连接
# 因此不会触发它。总时限不重置：远长于一次 8000 字脚本的正常耗时
# （慢网络下约一分半），又不会让这种空转一直占着工作线程。
_EDGE_TTS_TOTAL_TIMEOUT_SECONDS = 600.0


_AZURE_VOICES_DATA_FILE = os.path.join(
    os.path.dirname(__file__), "azure_voices.json"
)
_azure_voices_cache = None


def _load_azure_voices() -> list[dict]:
    global _azure_voices_cache
    if _azure_voices_cache is None:
        with open(_AZURE_VOICES_DATA_FILE, "r", encoding="utf-8") as f:
            _azure_voices_cache = json.load(f)
    return _azure_voices_cache


def get_all_azure_voices(filter_locals=None) -> list[str]:
    voices = []
    for item in _load_azure_voices():
        name = item["name"]
        gender = item["gender"]
        # 应用过滤条件
        if filter_locals and any(
            name.lower().startswith(fl.lower()) for fl in filter_locals
        ):
            voices.append(f"{name}-{gender}")
        elif not filter_locals:
            voices.append(f"{name}-{gender}")

    voices.sort()
    return voices


def get_edge_voices() -> list[str]:
    return [value for value in get_all_azure_voices() if "V2" not in value]


def get_azure_v2_voices() -> list[str]:
    return [value for value in get_all_azure_voices() if "V2" in value]


def convert_rate_to_percent(rate: float) -> str:
    # edge-tts requires a sign-prefixed percentage (e.g. "+0%", "-20%").
    # Rounding can yield 0 for rates near but not equal to 1.0 (e.g. 1.004,
    # 0.997); those must still be returned as "+0%", not the unsigned "0%"
    # which edge-tts rejects with ValueError: Invalid rate '0%'.
    # API 或批处理调用可能传入 0、0.0、None 或无法转换的空值；这些值不代表
    # 合法语速，直接计算会变成 -100% 或抛异常。这里统一回退到正常语速，
    # 避免生成极慢音频或让 TTS 流程在边界输入下失败。
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        rate = 1.0
    if not math.isfinite(rate) or rate <= 0:
        rate = 1.0
    percent = round((rate - 1.0) * 100)
    if percent >= 0:
        return f"+{percent}%"
    return f"{percent}%"


# edge-tts expands short names such as en-US-AriaNeural itself, but its pattern
# rejects a locale with a script subtag (iu-Cans-CA-SiqiniqNeural).
_EDGE_SCRIPT_SUBTAG_VOICE = re.compile(r"^([a-z]{2,3}-[A-Z][a-z]{3}-[A-Z]{2})-(\w+Neural)$")


def create_edge_tts_communicate(
    text: str, voice_name: str, rate_str: str
) -> edge_tts.Communicate:
    """
    按当前已安装的 edge_tts 版本构造 Communicate 对象。

    背景：
    1. 主线代码已经升级到 edge_tts 7.x，并使用 `boundary` 参数拿到更细的边界事件；
    2. 但 Windows 便携包如果更新失败，现场环境可能仍然停留在旧版 edge_tts；
    3. 旧版 `Communicate.__init__()` 不接受 `boundary`，会直接抛出
       `unexpected keyword argument 'boundary'`，导致整个 TTS 链路失败。

    因此这里先根据构造函数签名探测当前版本支持的参数，再决定是否传入
    `boundary`，让同一份代码同时兼容旧版和新版依赖。
    """
    communicate_kwargs = {"rate": rate_str}
    communicate_signature = inspect.signature(edge_tts.Communicate)

    if "boundary" in communicate_signature.parameters:
        communicate_kwargs["boundary"] = "WordBoundary"

    # Pass those voices in the full form that edge-tts sends for every voice.
    script_subtag_voice = _EDGE_SCRIPT_SUBTAG_VOICE.match(voice_name)
    if script_subtag_voice:
        locale, name = script_subtag_voice.groups()
        voice_name = f"Microsoft Server Speech Text to Speech Voice ({locale}, {name})"

    return edge_tts.Communicate(text, voice_name, **communicate_kwargs)


def get_edge_tts_timeout_seconds() -> Union[float, None]:
    """
    获取 Azure TTS V1 流式请求的“无数据”超时时间。

    背景：
    Edge consumer TTS 在网络不通、服务端限流、voice 与文本语言不匹配等场景下，
    可能长时间卡在 `stream_sync()` 内部，日志只停留在 `start`。这里提供一个
    默认超时，避免 WebUI 任务长期无反馈。

    超时按“连续多久没有收到任何事件”计算，而不是整条音频的绝对截止时间。
    `video_script` 最长 8000 字符，慢网络下合法音频本身就可能需要一分钟以上
    才能传完；只要数据仍在到达就必须让它完成。真正卡死的连接在超时时间内
    没有任何事件，仍会被中止。另有 10 分钟总时限，字幕边界事件不能把它
    往后推；只有音频也在持续到达的长脚本才会在这个上限之内读完。

    使用方式：
    - 默认 30 秒无数据即中止，远大于常见短视频脚本的首包等待时间；
    - 如用户处于高延迟代理环境，可在 `config.toml` 里设置
      `edge_tts_timeout = 60`；
    - 设置为 0 或负数表示显式禁用超时，保留完全向后兼容。
    """
    raw_timeout = config.app.get(
        "edge_tts_timeout", _DEFAULT_EDGE_TTS_TIMEOUT_SECONDS
    )
    try:
        timeout_seconds = float(raw_timeout)
    except (TypeError, ValueError):
        logger.warning(
            "invalid edge_tts_timeout: "
            f"{raw_timeout}, fallback to {_DEFAULT_EDGE_TTS_TIMEOUT_SECONDS}s"
        )
        timeout_seconds = _DEFAULT_EDGE_TTS_TIMEOUT_SECONDS

    if timeout_seconds <= 0:
        return None

    return timeout_seconds


def _stream_edge_tts_sync_with_timeout(
    communicate,
    on_chunk,
    timeout_seconds: float,
    total_timeout_seconds: float = _EDGE_TTS_TOTAL_TIMEOUT_SECONDS,
) -> None:
    """
    带无数据超时地消费 edge_tts 7.x 的同步流。

    实现原因：
    `stream_sync()` 本身是阻塞迭代器，网络层卡住时主线程无法及时恢复。
    这里把阻塞迭代放到 daemon 线程中，主线程通过 Queue 获取 chunk，
    连续 `timeout_seconds` 没有收到任何事件时抛出 TimeoutError，让外层重试
    和错误日志继续工作。每收到一个事件都会重新计时，否则长脚本在慢网络上
    会在音频仍在正常传输时被绝对截止时间误杀。总时限不随事件重置，避免
    只有字幕边界、没有音频的流一直占住工作线程。

    注意：
    直接消费 SDK 的异步流，绕过 stream_sync 内部的无界队列。队列只保留
    一块数据；超时或回调失败会取消异步生产者并关闭网络流。仅支持同步流的
    适配器在阻塞读取返回后协作退出，不会继续累积已被放弃的数据。
    """
    stream_queue = queue.Queue(maxsize=1)
    stopped = threading.Event()
    # Set on the producer loop each time the consumer takes an item.
    item_taken = asyncio.Event()
    producer_loop = None
    producer_task = None

    def _put(item):
        while not stopped.is_set():
            try:
                stream_queue.put(item, timeout=0.05)
                return True
            except queue.Full:
                continue
        return False

    async def _put_async(item):
        while not stopped.is_set():
            # Clear before the put, so a take right after it still wakes us.
            item_taken.clear()
            try:
                stream_queue.put_nowait(item)
                return True
            except queue.Full:
                # Resume as soon as the consumer takes the pending item. The
                # timeout only re-checks `stopped`; cancellation still works.
                try:
                    await asyncio.wait_for(item_taken.wait(), timeout=0.05)
                except TimeoutError:
                    pass
        return False

    def _wake_producer():
        if producer_loop is not None:
            try:
                producer_loop.call_soon_threadsafe(item_taken.set)
            except RuntimeError:
                pass  # The producer already finished and closed its loop.

    async def _produce_async():
        if stopped.is_set():
            return
        stream = communicate.stream()
        try:
            async for chunk in stream:
                if not await _put_async(("chunk", chunk)):
                    return
            await _put_async(("done", None))
        except Exception as error:
            await _put_async(("error", error))
        finally:
            close_stream = getattr(stream, "aclose", None)
            if callable(close_stream):
                await close_stream()

    def _produce_chunks():
        nonlocal producer_loop, producer_task
        # The SDK's stream_sync() has its own unbounded queue/executor. Using
        # its async source directly lets cancellation reach the network read.
        if callable(getattr(communicate, "stream", None)):
            producer_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(producer_loop)
            producer_task = producer_loop.create_task(_produce_async())
            if stopped.is_set():
                producer_task.cancel()
            try:
                producer_loop.run_until_complete(producer_task)
            except asyncio.CancelledError:
                pass
            finally:
                producer_loop.run_until_complete(producer_loop.shutdown_asyncgens())
                producer_loop.close()
            return
        # Compatibility for stream_sync-only adapters: cooperative termination
        # after a blocked read returns, with the same bounded mailbox.
        stream = None
        try:
            stream = communicate.stream_sync()
            for chunk in stream:
                if not _put(("chunk", chunk)):
                    return
            _put(("done", None))
        except Exception as error:
            _put(("error", error))
        finally:
            close_stream = getattr(stream, "close", None)
            if callable(close_stream):
                close_stream()

    thread = threading.Thread(target=_produce_chunks, daemon=True)
    thread.start()

    started = time.monotonic()
    idle_deadline = started + timeout_seconds
    overall_deadline = started + total_timeout_seconds
    try:
        while True:
            now = time.monotonic()
            if now >= overall_deadline:
                raise TimeoutError(
                    f"edge_tts stream exceeded the {total_timeout_seconds:g}s "
                    "overall limit"
                )
            if now >= idle_deadline:
                raise TimeoutError(
                    f"edge_tts stream timed out after {timeout_seconds:g}s "
                    "without data"
                )
            remaining_seconds = min(idle_deadline, overall_deadline) - now
            try:
                item_type, payload = stream_queue.get(
                    timeout=min(0.5, remaining_seconds)
                )
            except queue.Empty:
                continue
            # 音频和字幕边界都说明连接仍在传输，无数据计时重新开始。
            # 总时限不重置：持续的边界事件也不能把任务无限期挂住。
            idle_deadline = time.monotonic() + timeout_seconds
            _wake_producer()
            if item_type == "chunk":
                on_chunk(payload)
            elif item_type == "error":
                raise payload
            elif item_type == "done":
                return
    finally:
        stopped.set()
        if producer_loop is not None and producer_task is not None:
            try:
                producer_loop.call_soon_threadsafe(producer_task.cancel)
            except RuntimeError:
                pass  # The producer already finished and closed its loop.


def stream_edge_tts_chunks(
    communicate,
    on_chunk,
    timeout_seconds: Union[float, None] = None,
    total_timeout_seconds: Union[float, None] = None,
) -> None:
    """
    统一消费 edge_tts 的同步流和旧版异步流。

    edge_tts 7.x 提供 `stream_sync()`，可以在同步函数里直接迭代；
    更早的版本通常只有异步 `stream()`。为了让 `azure_tts_v1()` 在
    旧依赖残留场景下仍能继续工作，这里统一做一层流式兼容。

    Args:
        communicate: edge_tts.Communicate 实例
        on_chunk: 每拿到一个事件块时执行的回调
        timeout_seconds: 连续多久没有收到事件即中止；为 None 时不启用超时。
            长音频整体耗时可以超过该值，只要期间仍有数据到达。
        total_timeout_seconds: 从开始读取起的总时限，不因事件重置。
            为 None 时使用 10 分钟默认值。仅在启用无数据超时时生效。
    """
    if total_timeout_seconds is None:
        total_timeout_seconds = _EDGE_TTS_TOTAL_TIMEOUT_SECONDS
    if hasattr(communicate, "stream_sync"):
        if timeout_seconds:
            _stream_edge_tts_sync_with_timeout(
                communicate, on_chunk, timeout_seconds, total_timeout_seconds
            )
            return

        for chunk in communicate.stream_sync():
            on_chunk(chunk)
        return

    if not hasattr(communicate, "stream"):
        raise AttributeError("edge_tts communicate object has no stream method")

    async def _consume_async_stream(idle_timeout, total_timeout):
        started = time.monotonic()
        stream = communicate.stream()
        iterator = stream.__aiter__()
        try:
            while True:
                now = time.monotonic()
                if idle_timeout and now - started >= total_timeout:
                    raise TimeoutError(
                        f"edge_tts stream exceeded the {total_timeout:g}s "
                        "overall limit"
                    )
                try:
                    if idle_timeout:
                        remaining_total = total_timeout - (now - started)
                        waiting_on_overall_limit = remaining_total <= idle_timeout
                        chunk = await asyncio.wait_for(
                            iterator.__anext__(),
                            timeout=min(idle_timeout, remaining_total),
                        )
                    else:
                        waiting_on_overall_limit = False
                        chunk = await iterator.__anext__()
                except StopAsyncIteration:
                    return
                except TimeoutError:
                    if waiting_on_overall_limit:
                        raise TimeoutError(
                            f"edge_tts stream exceeded the {total_timeout:g}s "
                            "overall limit"
                        ) from None
                    raise TimeoutError(
                        f"edge_tts stream timed out after {idle_timeout:g}s "
                        "without data"
                    ) from None
                on_chunk(chunk)
        finally:
            close_stream = getattr(stream, "aclose", None)
            if callable(close_stream):
                await close_stream()

    # 这里显式创建独立事件循环，而不是复用外部上下文，目的是避免
    # 在同步调用栈里遇到“当前线程没有事件循环”或跨线程复用循环的问题。
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(
            _consume_async_stream(timeout_seconds, total_timeout_seconds)
        )
    finally:
        loop.close()


def azure_tts_v1(
    text: str, voice_name: str, voice_rate: float, voice_file: str
) -> Union[SubMaker, None]:
    voice_name = parse_voice_name(voice_name)
    text = text.strip()
    rate_str = convert_rate_to_percent(voice_rate)
    for i in range(3):
        temp_path = None
        try:
            logger.info(f"start, voice name: {voice_name}, try: {i + 1}")

            # 这里同时兼容 edge_tts 7.x 和旧版便携包里可能残留的老依赖：
            # 1. 新版支持 `boundary` + `stream_sync()`
            # 2. 旧版不支持 `boundary`，且通常只暴露异步 `stream()`
            tts_audio.ensure_file_path_exists(voice_file)
            communicate = create_edge_tts_communicate(text, voice_name, rate_str)
            sub_maker = edge_tts.SubMaker()
            timeout_seconds = get_edge_tts_timeout_seconds()

            descriptor, temp_path = tempfile.mkstemp(
                prefix=".edge-tts-",
                suffix=os.path.splitext(voice_file)[1] or ".mp3",
                dir=os.path.dirname(os.path.abspath(voice_file)),
            )
            with os.fdopen(descriptor, "wb") as file:
                def _handle_chunk(chunk):
                    chunk_type = chunk["type"]
                    if chunk_type == "audio":
                        file.write(chunk["data"])
                    elif chunk_type in ["WordBoundary", "SentenceBoundary"]:
                        # 无论来自 7.x 的同步流，还是旧版异步流，只要事件结构
                        # 里仍有边界信息，就统一喂给 SubMaker，保证后续字幕链路
                        # 仍然走项目现有逻辑。
                        sub_maker.feed(chunk)

                stream_edge_tts_chunks(
                    communicate, _handle_chunk, timeout_seconds=timeout_seconds
                )

            # Edge can finish a stream with timing events but no audio payload.
            # Those events produce a nonempty SRT, yet the MP3 is unplayable.
            if os.path.getsize(temp_path) == 0:
                logger.warning("failed, edge tts stream contained no audio")
                continue

            if not sub_maker.get_srt():
                logger.warning("failed, sub_maker.get_srt() is empty")
                continue

            # Audio and its timing belong to this same completed attempt.
            # Failed retries must not replace previously successful narration.
            os.replace(temp_path, voice_file)
            temp_path = None
            logger.info(f"completed, output file: {voice_file}")
            return sub_maker
        except Exception as e:
            logger.error(f"failed, error: {str(e)}")
        finally:
            if temp_path is not None:
                try:
                    os.remove(temp_path)
                except OSError as remove_error:
                    logger.warning(
                        "failed to remove temporary Edge TTS audio: "
                        f"{temp_path}, error: {remove_error}"
                    )
    return None


def _build_azure_v2_ssml(text: str, voice_name: str, voice_rate: float) -> str:
    """构造 Azure Speech V2 使用的 SSML，并安全规范化语速参数。"""
    try:
        normalized_rate = float(voice_rate)
    except (TypeError, ValueError):
        normalized_rate = 1.0
    normalized_rate = max(0.25, min(4.0, normalized_rate))

    voice_locale_parts = voice_name.split("-", 2)
    voice_locale = (
        "-".join(voice_locale_parts[:2])
        if len(voice_locale_parts) >= 2
        else "en-US"
    )
    escaped_text = escape(text)
    escaped_voice_locale = escape(voice_locale, {'"': "&quot;"})
    escaped_voice_name = escape(voice_name, {'"': "&quot;"})
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        f'xml:lang="{escaped_voice_locale}">'
        f'<voice name="{escaped_voice_name}">'
        f'<prosody rate="{normalized_rate:g}">{escaped_text}</prosody>'
        "</voice></speak>"
    )


def azure_tts_v2(
    text: str,
    voice_name: str,
    voice_file: str,
    voice_rate: float = 1.0,
) -> Union[SubMaker, None]:
    voice_name = is_azure_v2_voice(voice_name)
    if not voice_name:
        logger.error(f"invalid voice name: {voice_name}")
        raise ValueError(f"invalid voice name: {voice_name}")
    text = text.strip()
    ssml = _build_azure_v2_ssml(text, voice_name, voice_rate)

    def _format_duration_to_offset(duration) -> int:
        if isinstance(duration, timedelta):
            # Speech SDK durations are timedeltas; integer arithmetic retains
            # all microseconds and also handles zero/exact-second durations.
            return ((duration.days * 86400 + duration.seconds) * 1000000
                    + duration.microseconds) * 10
        if isinstance(duration, int):
            return duration
        return 0

    for i in range(3):
        temporary_audio = None
        audio_config = None
        speech_synthesizer = None
        try:
            logger.info(
                f"start, voice name: {voice_name}, rate: {voice_rate}, try: {i + 1}"
            )

            import azure.cognitiveservices.speech as speechsdk

            sub_maker = tts_audio.ensure_legacy_submaker_fields(SubMaker())

            def speech_synthesizer_word_boundary_cb(evt: speechsdk.SessionEventArgs):
                # print('WordBoundary event:')
                # print('\tBoundaryType: {}'.format(evt.boundary_type))
                # print('\tAudioOffset: {}ms'.format((evt.audio_offset + 5000)))
                # print('\tDuration: {}'.format(evt.duration))
                # print('\tText: {}'.format(evt.text))
                # print('\tTextOffset: {}'.format(evt.text_offset))
                # print('\tWordLength: {}'.format(evt.word_length))

                # Punctuation has events of its own. They are not spoken, and as
                # captions they would stand alone or start a sentence too early.
                if evt.boundary_type == speechsdk.SpeechSynthesisBoundaryType.Punctuation:
                    return

                duration = _format_duration_to_offset(evt.duration)
                offset = _format_duration_to_offset(evt.audio_offset)
                sub_maker.subs.append(evt.text)
                sub_maker.offset.append((offset, offset + duration))

            # Creates an instance of a speech config with specified subscription key and service region.
            speech_key = config.azure.get("speech_key", "")
            service_region = config.azure.get("speech_region", "")
            if not speech_key or not service_region:
                logger.error("Azure speech key or region is not set")
                return None

            # File and default-speaker output are mutually exclusive SDK modes.
            # Let each attempt own a private file, never the last good export.
            tts_audio.ensure_file_path_exists(voice_file)
            descriptor, temporary_audio = tempfile.mkstemp(
                prefix=".azure-tts-", suffix=".mp3",
                dir=os.path.dirname(os.path.abspath(voice_file)),
            )
            os.close(descriptor)
            audio_config = speechsdk.audio.AudioOutputConfig(filename=temporary_audio)
            speech_config = speechsdk.SpeechConfig(
                subscription=speech_key, region=service_region
            )
            speech_config.speech_synthesis_voice_name = voice_name
            # speech_config.set_property(property_id=speechsdk.PropertyId.SpeechServiceResponse_RequestSentenceBoundary,
            #                            value='true')
            speech_config.set_property(
                property_id=speechsdk.PropertyId.SpeechServiceResponse_RequestWordBoundary,
                value="true",
            )

            speech_config.set_speech_synthesis_output_format(
                speechsdk.SpeechSynthesisOutputFormat.Audio48Khz192KBitRateMonoMp3
            )
            speech_synthesizer = speechsdk.SpeechSynthesizer(
                audio_config=audio_config, speech_config=speech_config
            )
            speech_synthesizer.synthesis_word_boundary.connect(
                speech_synthesizer_word_boundary_cb
            )

            # speak_text_async() 不支持语速参数。使用 SSML prosody 后，试听和
            # 正式生成都会按 WebUI/API 传入的 voice_rate 调整语速。
            result = speech_synthesizer.speak_ssml_async(ssml).get()
            if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
                if os.path.getsize(temporary_audio) <= 0:
                    logger.error("Azure completed without audio; preserve the previous export")
                    return None
                # Release SDK file-output owners before publication, including
                # on Windows where an open handle can prevent replacement.
                speech_synthesizer = None
                audio_config = None
                os.replace(temporary_audio, voice_file)
                temporary_audio = None
                logger.success(f"azure v2 speech synthesis succeeded: {voice_file}")
                return sub_maker
            elif result.reason == speechsdk.ResultReason.Canceled:
                cancellation_details = result.cancellation_details
                logger.error(
                    f"azure v2 speech synthesis canceled: {cancellation_details.reason}"
                )
                if cancellation_details.reason == speechsdk.CancellationReason.Error:
                    logger.error(
                        f"azure v2 speech synthesis error: {cancellation_details.error_details}"
                    )
            logger.info(f"completed, output file: {voice_file}")
        except Exception as e:
            logger.error(f"failed, error: {str(e)}")
        finally:
            # Exceptions/cancellation can also leave the SDK output owner alive.
            # Drop all file owners before attempting to remove its staged file.
            speech_synthesizer = None
            audio_config = None
            if temporary_audio is not None:
                try:
                    os.remove(temporary_audio)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    logger.warning(f"failed to remove staged Azure audio: {exc}")
    return None


def synthesize_azure(text, voice_name, voice_rate, voice_file, voice_volume):
    return azure_tts_v2(
        text,
        voice_name,
        voice_file,
        voice_rate=voice_rate,
    )


def synthesize_edge(text, voice_name, voice_rate, voice_file, voice_volume):
    return azure_tts_v1(text, voice_name, voice_rate, voice_file)
