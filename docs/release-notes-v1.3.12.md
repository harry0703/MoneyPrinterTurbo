[English](#en-v1.3.12) | [中文](#cn-v1.3.12)

<h2 id="en-v1.3.12">Highlights</h2>

- Added the **MoneyPrinterTurbo desktop app** for macOS 14 or later (Apple Silicon), Windows x64, and Ubuntu 22.04 x64. The app runs the existing WebUI and bundles Python, project dependencies, FFmpeg, and ffprobe. Open or change the storage folder from Settings → General.
- Added **Modelflare text-to-video** as an AI material source in the WebUI, API, and CLI. It defaults to Wan 3.0 Prime and asks for confirmation before submitting paid clip generation.
- Added **Modelflare, ModelGo, TeamoRouter, TrustedRouter, LLMTR, WorldRouter, and Impact Relay** as LLM providers.
- Added **Fish Audio S3 Pro** and switched its default voice model to `s3-pro-free`. Existing configurations can still use `s2.1-pro-free`.

## Fixes and Improvements

- Changed WaveSpeed's default text-to-video model to Wan 3.0 so it can submit 3-second clips. Explicitly configured models are still used. Changed the default model for FutureInfra and LiteLLM to `openai/gpt-6-luna`.
- Fixed videos ending before the narration by counting the frames actually written during clip assembly. Local video projects now end each scene on a video frame boundary and fill any gap after the narration with silence.
- Reject scripts cut off at the model's output token limit. Complete, valid JSON for search terms and social metadata can still be used.
- Keep closing quotes and brackets on the subtitle line they close, including quotations that span multiple lines. Fixed CLI rendering with subtitle fonts in subfolders.
- Treat blank API voice names as omitted and let blank CLI batch entries inherit the batch voice. SiliconFlow TTS now uses speed `1.0` when `voice_rate` is `null`.
- Mark interrupted Redis tasks as failed when a worker's lease expires, free the execution slot, and reject stale updates from that worker.
- Include Aigei preview-frame and orientation-model downloads in opt-in HTTP tracing. Improved Korean WebUI translations and aligned the English and Japanese setup guides.
- Updated `python-multipart`, `multidict`, `pyasn1`, and `setuptools` to address dependency security advisories.

## What's Changed

- Cross-platform desktop app and Modelflare video generation. [Desktop app](https://github.com/harry0703/MoneyPrinterTurbo/commit/3837b07822) · [Modelflare video](https://github.com/harry0703/MoneyPrinterTurbo/commit/ff101ed363)
- New LLM providers, with contributions from @2867297362mjb-sketch, @jperla, @knowhycodata, @Opgeek-1, and @regimen9u. [Modelflare and ModelGo](https://github.com/harry0703/MoneyPrinterTurbo/commit/b097bebe2a) · [#1847](https://github.com/harry0703/MoneyPrinterTurbo/pull/1847) · [#1850](https://github.com/harry0703/MoneyPrinterTurbo/pull/1850) · [#1856](https://github.com/harry0703/MoneyPrinterTurbo/pull/1856) · [#1860](https://github.com/harry0703/MoneyPrinterTurbo/pull/1860) · [#1876](https://github.com/harry0703/MoneyPrinterTurbo/pull/1876)
- Fish Audio, WaveSpeed, and LLM defaults by @lumpinif, @chengzeyi, and @CodeWithEugene. [#1868](https://github.com/harry0703/MoneyPrinterTurbo/pull/1868) · [#1842](https://github.com/harry0703/MoneyPrinterTurbo/pull/1842) · [#1869](https://github.com/harry0703/MoneyPrinterTurbo/pull/1869)
- Clip coverage and local scene timing by @HEOJUNFO and @Lanqiao-Luca. [#1862](https://github.com/harry0703/MoneyPrinterTurbo/pull/1862) · [#1863](https://github.com/harry0703/MoneyPrinterTurbo/pull/1863)
- Truncated scripts and expired Redis worker tasks by @HEOJUNFO. [#1845](https://github.com/harry0703/MoneyPrinterTurbo/pull/1845) · [#1811](https://github.com/harry0703/MoneyPrinterTurbo/pull/1811)
- Subtitle punctuation, nested font paths, and TTS defaults by @JayPokale, @nurlanmnn, and @leninworld. [#1849](https://github.com/harry0703/MoneyPrinterTurbo/pull/1849) · [#1872](https://github.com/harry0703/MoneyPrinterTurbo/pull/1872) · [#1857](https://github.com/harry0703/MoneyPrinterTurbo/pull/1857) · [#1867](https://github.com/harry0703/MoneyPrinterTurbo/pull/1867)
- Aigei tracing, Korean WebUI translations, and dependency updates by @RerankerGuo, @CokeRoach, and @samuelrojas-dev. [#1858](https://github.com/harry0703/MoneyPrinterTurbo/pull/1858) · [#1879](https://github.com/harry0703/MoneyPrinterTurbo/pull/1879) · [#1859](https://github.com/harry0703/MoneyPrinterTurbo/pull/1859)

**Full Changelog** · [v1.3.11...v1.3.12](https://github.com/harry0703/MoneyPrinterTurbo/compare/v1.3.11...v1.3.12)

---

<h2 id="cn-v1.3.12">重点更新</h2>

- 新增 **MoneyPrinterTurbo 桌面版**，支持 macOS 14 及以上（Apple Silicon）、Windows x64 和 Ubuntu 22.04 x64。桌面版使用现有 WebUI，内置 Python、项目依赖、FFmpeg 和 ffprobe，可在「设置 → 常规」打开或更改存储目录。
- 新增 **Modelflare 文生视频**素材来源，支持 WebUI、API 和 CLI。默认使用 Wan 3.0 Prime，提交付费片段生成前需确认。
- 新增 **Modelflare、ModelGo、TeamoRouter、TrustedRouter、LLMTR、WorldRouter 和 Impact Relay** 大模型服务。
- 新增 **Fish Audio S3 Pro**，默认配音模型改为 `s3-pro-free`，已有配置仍可使用 `s2.1-pro-free`。

## 修复与改进

- WaveSpeed 默认文生视频模型改为 Wan 3.0，可直接提交 3 秒片段。显式指定的模型仍然生效。FutureInfra 和 LiteLLM 的默认模型改为 `openai/gpt-6-luna`。
- 拼接素材时按实际写入的帧数计算时长，修复成片早于旁白结束的问题。本地视频项目会将场景结尾对齐到视频帧边界，旁白结束后的空余时间补静音。
- 拒绝因模型输出达到 token 上限而截断的文案。仍可使用完整且校验通过的素材搜索关键词和社交文案 JSON。
- 让右引号和右括号留在其结束的字幕行，支持跨行引用。修复 CLI 使用子目录中的字幕字体时渲染失败的问题。
- API 传入空白音色时使用默认音色，CLI 批任务的空白音色继承批次设置。SiliconFlow TTS 在 `voice_rate` 为 `null` 时使用 `1.0` 倍语速。
- Redis 工作进程租约过期后，将中断的任务标记为失败并释放并发名额，同时拒绝该进程后续写入过期的任务状态。
- 开启 HTTP 请求追踪后，可查看爱给网预览帧和视频方向识别模型的下载请求。完善韩语 WebUI 翻译，同步英文和日文的安装说明。
- 更新 `python-multipart`、`multidict`、`pyasn1` 和 `setuptools`，修复相关依赖的安全问题。

## 主要变更

- 跨平台桌面版和 Modelflare 文生视频接入。 [桌面版](https://github.com/harry0703/MoneyPrinterTurbo/commit/3837b07822) · [Modelflare 文生视频](https://github.com/harry0703/MoneyPrinterTurbo/commit/ff101ed363)
- 新增大模型服务，感谢 @2867297362mjb-sketch、@jperla、@knowhycodata、@Opgeek-1 和 @regimen9u。 [Modelflare 和 ModelGo](https://github.com/harry0703/MoneyPrinterTurbo/commit/b097bebe2a) · [#1847](https://github.com/harry0703/MoneyPrinterTurbo/pull/1847) · [#1850](https://github.com/harry0703/MoneyPrinterTurbo/pull/1850) · [#1856](https://github.com/harry0703/MoneyPrinterTurbo/pull/1856) · [#1860](https://github.com/harry0703/MoneyPrinterTurbo/pull/1860) · [#1876](https://github.com/harry0703/MoneyPrinterTurbo/pull/1876)
- Fish Audio、WaveSpeed 和大模型默认值更新，感谢 @lumpinif、@chengzeyi 和 @CodeWithEugene。 [#1868](https://github.com/harry0703/MoneyPrinterTurbo/pull/1868) · [#1842](https://github.com/harry0703/MoneyPrinterTurbo/pull/1842) · [#1869](https://github.com/harry0703/MoneyPrinterTurbo/pull/1869)
- 素材拼接时长和本地场景帧对齐，感谢 @HEOJUNFO 和 @Lanqiao-Luca。 [#1862](https://github.com/harry0703/MoneyPrinterTurbo/pull/1862) · [#1863](https://github.com/harry0703/MoneyPrinterTurbo/pull/1863)
- 截断文案和 Redis 工作进程租约过期处理，感谢 @HEOJUNFO。 [#1845](https://github.com/harry0703/MoneyPrinterTurbo/pull/1845) · [#1811](https://github.com/harry0703/MoneyPrinterTurbo/pull/1811)
- 字幕标点、字体子目录和配音默认值修复，感谢 @JayPokale、@nurlanmnn 和 @leninworld。 [#1849](https://github.com/harry0703/MoneyPrinterTurbo/pull/1849) · [#1872](https://github.com/harry0703/MoneyPrinterTurbo/pull/1872) · [#1857](https://github.com/harry0703/MoneyPrinterTurbo/pull/1857) · [#1867](https://github.com/harry0703/MoneyPrinterTurbo/pull/1867)
- 爱给网请求追踪、韩语 WebUI 翻译和依赖更新，感谢 @RerankerGuo、@CokeRoach 和 @samuelrojas-dev。 [#1858](https://github.com/harry0703/MoneyPrinterTurbo/pull/1858) · [#1879](https://github.com/harry0703/MoneyPrinterTurbo/pull/1879) · [#1859](https://github.com/harry0703/MoneyPrinterTurbo/pull/1859)

**完整变更记录** · [v1.3.11...v1.3.12](https://github.com/harry0703/MoneyPrinterTurbo/compare/v1.3.11...v1.3.12)
