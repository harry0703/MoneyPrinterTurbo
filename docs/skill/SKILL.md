---
name: moneyprinterturbo-video
description: Use this skill whenever the user wants to create a finished video from a topic, title, idea, prompt, or script with MoneyPrinterTurbo. This includes short-form, voice-over, educational, marketing, social-media, and stock-footage videos. Also use it when the user mentions MoneyPrinterTurbo, provides this Skill URL, asks an AI agent to install or configure MoneyPrinterTurbo, needs missing API keys identified, wants a failed generation repaired, or wants a generated MP4 located and delivered. Use this skill when the expected outcome is a final video file, not setup instructions.
compatibility: Requires an AI agent with terminal, network, filesystem, and long-running command support. Supports macOS and Windows and uses uv exclusively.
metadata:
  author: "harry0703@hotmail.com"
  version: "1.3.2"
  upstream: "https://github.com/harry0703/MoneyPrinterTurbo"
---

# MoneyPrinterTurbo Video Generation

The user only needs to provide a video topic or script. Complete installation, configuration reuse, generation, waiting, and final MP4 delivery automatically. Do not stop after giving instructions or commands.

## Required Behavior

1. Ask the user only for required API credentials that are missing, rejected, or unusable. Combine all required credentials into one request.
2. Do not ask for confirmation before installing, generating, waiting, using defaults, or returning the result.
3. Do not create or repeatedly update a detailed plan for a standard generation request. Send one short progress update and execute.
4. Run the helper as one foreground command with a timeout of at least 20 minutes.
5. Never poll with `sleep`, `echo`, `ps`, repeated `ls`, or repeated `tail`. If the terminal returns a resumable session ID, continue waiting on that same session.
6. Do not read the full log after success. Read only the short reported error or the relevant log tail after failure.
7. Never print API keys, tokens, the full `config.toml`, or credential-bearing configuration fragments.

## Defaults

Unless the user requests otherwise, generate one Chinese `9:16` portrait video with Pexels footage, the default Chinese Edge TTS voice, subtitles, and background music. Install MoneyPrinterTurbo under the user's home directory.

## Execution

### 1. Locate the helper

Resolve `SKILL_DIR` from this `SKILL.md` file. The helper is the adjacent `mpt_agent.py`. Set the terminal tool's working directory to `SKILL_DIR` and invoke the helper by its relative filename. Do not put the absolute helper path in the command, and do not run an extra `ls` or `dir` check.

This is required on Windows because some agent terminal validators remove backslashes from absolute paths embedded in commands. Using `mpt_agent.py` with `workdir=SKILL_DIR` avoids that failure and works on both macOS and Windows.

If the client loaded only the remote `SKILL.md`, download the helper from the official repository to a temporary directory, then use that temporary directory as the command working directory:

```text
https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/main/docs/skill/mpt_agent.py
```

### 2. Run the helper

Do not run a separate `uv --version` preflight. Run the helper directly. If the shell explicitly reports that uv is missing, install uv and retry the same helper command once.

macOS uv installation:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows PowerShell uv installation:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Use this foreground command with `workdir=SKILL_DIR` and a timeout of at least 20 minutes:

```bash
uv run --no-project --python 3.11 python mpt_agent.py --subject "<video topic>"
```

On Windows, do not try absolute backslash paths, absolute forward-slash paths, or copies in the workspace before this relative command. If a terminal tool reports `referenced_script_path_missing`, verify that its working directory is exactly `SKILL_DIR` and retry the relative command once. Do not cycle through path variants.

Do not use Docker, Conda, system pip, or a manually managed virtual environment.

## Exit Handling

### Exit code 0: deliver the result

Successful output has this form:

```text
MPT_RESULT
VIDEO_FILE=<absolute path>/final-1.mp4
TASK_DIR=<absolute path>/storage/tasks/<task_id>
LOG_FILE=<absolute path>/run-<task_id>.log
RESULT_FILE=<absolute path>/latest-result.json
```

`mpt_agent.py` emits `VIDEO_FILE` only after confirming that the file exists and is non-empty. Do not run another `ls`, `stat`, or file validation command.

If the terminal reports `exitCode=0` but truncates the output or returns a history-file reference without `MPT_RESULT`, do not infer failure and do not inspect old logs. Read this file once:

```text
~/MoneyPrinterTurbo/.agent-logs/moneyprinterturbo-video/latest-result.json
```

Treat `status=completed` as success. Return only the absolute video path and a concise description, for example:

```text
The video is ready.
Topic: ...
Video file: /absolute/path/to/final-1.mp4
Summary: Chinese portrait video with voice-over, subtitles, and background music.
```

### Exit code 10: request credentials once

`MPT_NEEDS_INPUT` includes only the required fields, recommended LLM providers and signup links, custom OpenAI-compatible requirements, and material-provider signup links. Ask only for the listed values and do not request credentials already found in `config.toml`.

After the user responds, rerun the same foreground command with only the required environment variables:

```text
MPT_LLM_PROVIDER
MPT_LLM_API_KEY
MPT_LLM_BASE_URL
MPT_LLM_MODEL_NAME
MPT_PEXELS_API_KEY
MPT_VOLCENGINE_ARK_API_KEY
MPT_OFOX_API_KEY
MPT_METASO_MINIMAX_API_KEY
MPT_MUAPI_API_KEY
MPT_USEAPI_TOKEN
MPT_CLIPCLOUD_API_KEY
MPT_INFISTAR_VIDEO_API_KEY
MPT_MODELFLARE_VIDEO_API_KEY
MPT_HIAPI_VIDEO_API_KEY
MPT_HOTAPI_VIDEO_API_KEY
MPT_JALAPENO_VIDEO_API_KEY
MPT_YIR_API_KEY
MPT_IMAGINEART_API_KEY
MPT_LOOPLING_API_KEY
MPT_STUDIOROUTER_API_KEY
MPT_BEATAPI_VIDEO_API_KEY
MPT_APIMODELS_VIDEO_API_KEY
```

When `SEEDANCE_CHARGE_CONFIRMATION_REQUIRED` is present, explain that every
generated Seedance clip creates a paid Ark task. Only after the user explicitly
confirms, rerun with `--confirm-seedance-charge`; never add this flag silently.

When `PIXELROUTER_CHARGE_CONFIRMATION_REQUIRED` is present, explain that
Pixel Router can charge for multiple generated clips to cover one voiceover.
Wait for explicit approval before adding `--confirm-pixelrouter-charge`.
Use `pixelrouter_api_key` in the local configuration or `PIXELROUTER_API_KEY`
in the environment. Keep the key out of chat and command arguments.

When `MARTLLM_CHARGE_CONFIRMATION_REQUIRED` is present, explain that MartLLM
can charge for multiple generated clips to cover one voiceover, each at most
`martllm_video_max_usd`. Wait for explicit approval before adding
`--confirm-martllm-charge`. Use `martllm_api_key` in the local configuration or
`MARTLLM_API_KEY` in the environment. Keep the key out of chat and command arguments.

When `WAVESPEED_CHARGE_CONFIRMATION_REQUIRED` is present, explain that every
generated WaveSpeed clip is billed per request by WaveSpeed. Only after the user
explicitly confirms, rerun with `--confirm-wavespeed-charge`; never add this
flag silently.

When `OFOX_CHARGE_CONFIRMATION_REQUIRED` is present, explain that every
generated OFox clip creates a paid task. Only after the user explicitly
confirms, rerun with `--confirm-ofox-charge`; never add this flag silently.

When `METASO_MINIMAX_CHARGE_CONFIRMATION_REQUIRED` is present, explain that
every generated MiniMax H3 clip creates a paid Metaso task. Only after the user
explicitly confirms, rerun with `--confirm-metaso-minimax-charge`; never add
this flag silently.

When `MUAPI_CHARGE_CONFIRMATION_REQUIRED` is present, explain that every
generated MuAPI clip creates a paid task. Only after the user explicitly
confirms, rerun with `--confirm-muapi-charge`; never add this flag silently.

When `USEAPI_CHARGE_CONFIRMATION_REQUIRED` is present, or the command stops
because `--confirm-useapi-charge` is required, explain which part of the run
spends credits on the user's own accounts connected to useapi.net: every
generated clip (Google AI plan, Kling AI account or Dreamina account), a Google
Vids, MiniMax or Mureka voice-over, or the background music. Only after the
user explicitly confirms, rerun with `--confirm-useapi-charge`; never add this
flag silently. Kling voices and the `acemusic:ace-step-1.5-xl` music model are
free and need no flag.
The `useapi_image` source uses the same `MPT_USEAPI_TOKEN`. Nano Banana images
need no confirmation flag; a Kling image model (`useapi_image_model` starting
with `kling-`) spends Kling credits and needs `--confirm-useapi-charge`, asked
for the same way.
When `USEAPI_TOKEN_URL` is present and the video source is not a useapi.net
one, the run uses a useapi.net voice-over (`--voice-name useapi-kling:<speakerId>` for Kling TTS,
`useapi-vids:<Name>` for Google Vids voices, `useapi-minimax:<voice_id>` for
MiniMax voices on the user's Hailuo/MiniMax account, `useapi-mureka:<id>` for
Mureka voices) or `--bgm-type useapi`
(AI background music from the service in `useapi_music_model`: Google Flow Music
by default, or ACE Music, Mureka, MiniMax or TemPolor as `<service>:<model>`). Ask for the useapi.net API token once and
pass it as `MPT_USEAPI_TOKEN`. Kling text-to-speech uses no Kling credits; a
Google Vids voice uses the Google plan's monthly Google Vids speech uses, a
MiniMax voice uses 1 MiniMax Audio credit a character (a free MiniMax Audio
account gets 10,000 credits a month), a Mureka voice about 20 Gold a minute of
the Mureka plan. For music, Google Flow Music makes one request with one or two songs (the first is used) on
the credits of the Google Flow Music plan, which Google AI plans include, ACE
Music v1 and v1.1 Preview use 4 ACE Music credits a request (ACE-Step v1.5 XL
uses none on any plan), Mureka uses Gold from the Mureka plan, MiniMax uses 300
MiniMax Audio credits a song (a free MiniMax Audio account has some) and
TemPolor uses tracks of the TemPolor plan, so mention that before choosing them for the user. A
`--video-music-prompt` longer than the chosen service and model accepts (512 to
2000 characters) is refused before anything is requested.

When `CLIPCLOUD_CHARGE_CONFIRMATION_REQUIRED` is present, explain that
`clipcloud_image` makes one ClipCloud image per segment, and that by default
the key's paid balance is used before its 25 free images a day. Only after the
user explicitly confirms, rerun with `--confirm-clipcloud-charge`; never add
this flag silently.

When `INFISTAR_CHARGE_CONFIRMATION_REQUIRED` is present, explain that every
generated Infistar clip creates a paid task. Only after the user explicitly
confirms, rerun with `--confirm-infistar-charge`; never add this flag silently.
Use the dedicated video key, separate from the Infistar LLM key.

When `MODELFLARE_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each
Modelflare clip creates a paid task. Use `--confirm-modelflare-charge` after the
user confirms. A media-capable video key takes priority over the Modelflare LLM key.

For `--video-source hiapi`, use `--confirm-hiapi-charge` once the user confirms
the generation charges. The video key falls back to `HIAPI_VIDEO_API_KEY` and
then to the configured HiAPI LLM key. [HiAPI video models](https://hiapi.ai/en/models?type=video)

For `--video-source hotapi`, use `--confirm-hotapi-charge` once the user confirms
the generation charges. The video key falls back to `HOTAPI_VIDEO_API_KEY` and
then to the configured HotAPI LLM key. [HotAPI video models](https://hotapi.ai/en/pricing)

When `YIR_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each Yir clip
creates a paid job. Use `--confirm-yir-charge` after the user confirms. The key
falls back to `YIR_API_KEY`. [Yir video models](https://yir.ai/models)

When `IMAGINEART_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each
ImagineArt clip creates a paid generation. Use `--confirm-imagineart-charge`
after the user confirms. The key falls back to `IMAGINE_API_KEY`.
[ImagineArt docs](https://platform.imagine.art/docs)

When `LOOPLING_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each
loopling clip is billed. Use `--confirm-loopling-charge` after the user
confirms. The key falls back to `LOOPLING_API_KEY`.
[loopling models and prices](https://loopling.ai/developers)

When `STUDIOROUTER_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each
Studio Router clip creates a paid job. Use `--confirm-studiorouter-charge` after
the user confirms. The key falls back to `STUDIOROUTER_API_KEY`.
[Studio Router video models](https://studiorouter.com/models)

When `APIMODELS_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each
APIMODELS clip creates a paid task (failed tasks cost $0.00). Use
`--confirm-apimodels-charge` after the user confirms. The video key falls back
to `APIMODELS_VIDEO_API_KEY` and `APIMODELS_API_KEY`.
[APIMODELS video pricing](https://apimodels.app/access/kling-api-pricing)

When `BEATAPI_CHARGE_CONFIRMATION_REQUIRED` is present, explain that each
BeatAPI clip creates a paid task. Use `--confirm-beatapi-charge` after the user
confirms. The video key falls back to `BEATAPI_VIDEO_API_KEY`, `BEATAPI_API_KEY`,
and then to the configured `beatapi_api_key`.
[BeatAPI video docs](https://beatapi.io/docs/video-api)

When `JALAPENO_CHARGE_CONFIRMATION_REQUIRED` is present, explain that every
generated Jalapeno Cloud clip creates a paid task. After the user confirms,
rerun with `--confirm-jalapeno-charge`. An empty video key reuses the
configured Jalapeno Cloud LLM key; a dedicated video key takes priority.

### Exit code 1: repair or report

Use `MPT_ERROR` and `LOG_FILE` to repair a recoverable problem and retry once. Ask the user only if the repair requires a new API key. If the retry fails, report the failed stage, a short error, and the log path.

If the helper cannot prepare dependencies with `uv`, it records `status=failed`
with an empty `video_files` list. No video task or log exists yet, so use
`MPT_ERROR` for details. If the helper reports that it could not update
`latest-result.json`, ignore the file for this run.

A terminal-tool path validation error is not a video-generation failure because the helper did not start. Correct the working directory and retry the relative command once. Never ask the user to copy `mpt_agent.py`, run commands manually, or confirm whether the agent should continue.

## Configuration and Background Fallback

The helper may read the complete local `config.toml` to reuse existing settings, but it must never print its contents. It reuses a working LLM provider automatically and validates configured Pexels keys through the authenticated My Collections endpoint before generation.

Use background mode only if the agent platform cannot wait for a foreground process. Wait for the platform's process-completion notification without polling, then read `latest-result.json` once.

## Scope

- Support macOS and Windows only.
- Use uv and the MoneyPrinterTurbo CLI only.
- Do not start Docker, WebUI, or API services.
- Do not run multiple video jobs concurrently.
- Pass additional video requirements after `--`. Run `cli.py --help` once only when an unfamiliar option must be verified.
