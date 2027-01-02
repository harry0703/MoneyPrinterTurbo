# WebUI Architecture

## Goals

- Keep the existing Streamlit application, widget IDs, configuration schema, task
  lifecycle, provider contracts, and visual behavior.
- Organize by feature rather than growing the single entry script or collecting
  unrelated helpers in a generic utilities directory.
- Keep the UI dependency direction one-way. Do not introduce a framework,
  dynamic plugin loader, new configuration store, or compatibility re-exports.

## Implemented layout

```text
webui/
  Main.py                 # startup and application-level orchestration
  core/
    settings.py           # nonblocking configuration access and validated reads
    session.py            # initial creation state and locale selection
    widgets.py            # stable localized keys, upload keys and choice controls
  accounts/               # ChatGPT/Codex/Kimi login and model controls
  settings/
    dialog.py             # tab order, open-panel composition, save ordering
    navigation.py         # dialog targets, filters, activation, readiness
    llm_panel.py          # LLM provider settings and connection test UI
    material_panel.py     # material category/provider selection in Settings
    publish.py            # automatic publishing setup
    system.py             # interface, desktop storage, logging, cache controls
    llm.py                # LLM guidance and regional endpoint settings
    material.py           # setup guides, library and image configuration forms
    material_video.py     # video provider credential, endpoint, and model forms
    provider_manager.py   # pure provider grouping and display policy
    provider_panel.py     # shared Streamlit list, heading, guide, and activation controls
    provider_readiness.py # local readiness checks
    tts.py                # TTS configuration forms and credential widget state
    transfer.py           # preset and credential backup validation, import/export UI
  features/
    loomloom.py           # effective account and endpoint identity
    audio/
      panel.py            # voice mode, provider and voice controls, audio settings composition
      preview.py          # sample/full playback, cache identity, and reusable narration
      voxcpm_panel.py     # per-task reference and prompt inputs and state reset
      useapi_panel.py     # Kling, Google Vids, MiniMax and Mureka voice lists and the Kling emotion choice
      voice_catalog.py    # refresh policy and session-scoped remote catalogs
                          # plus picker, metadata, duration estimates and BGM
    material/
      panel.py            # source selection, local uploads, and video rendering controls
      video_providers.py  # model controls, estimates, and scoped charge confirmations
    script/
      panel.py            # local LLM script action and backend choice
      loomloom_panel.py   # quote, confirmed script submission, remote polling and candidates
    subtitle/
      font_catalog.py     # discover files; read safe metadata
      panel.py            # existing subtitle settings and reset
    generation/
      controls.py         # Generate button, restore warnings, and result placement
      admission.py        # prerequisites and confirmed Provider inputs
      submission.py       # upload staging and background handoff
      run_view.py         # recovery, polling, terminal status and downloads
      progress.py         # pure projection of task state
      staging.py          # validated local upload batches and atomic task audio
      panel.py            # progress and diagnostic rendering
      loomloom_video.py   # video capability, quote and charge-confirmation controls
    tasks/
      actions.py          # validated open, download, playback and deletion operations
      panel.py            # task-manager popover, history, pagination and delete confirmation
      manager.py          # pagination rules
      history.py          # task history, active state, summaries and safe output names
      restore.py          # persisted task parameters and upload requirements
      restore_panel.py    # restore confirmation and session handoff
      restore_state.py    # apply restored task/portable preset before widget creation
  components/             # reusable Components v2 HTML/CSS/JS
  i18n/                   # existing translation resources
  styles.css, desktop.css # existing style loading paths
```

Main.py stays the Streamlit entry point. The root-level helper files have been
moved, not duplicated. The existing four-column order and application entry
remain unchanged. Configuration access resolves the current synchronized
section on each call, rather than holding a stale reference across reruns.
Feature functions accept the translator and other truly external inputs
explicitly. Font discovery is pure; the UI applies the same short TTL cache
with the directory as an explicit cache key.

## Dependency rules

1. Main composes feature panels and owns top-level session initialization.
2. Features, accounts, and settings may use core, components, and application
   services. Never import Main from an extracted module. Core does not import
   feature modules, accounts, or settings dialogs.
3. Backend providers and services must not depend on WebUI components. Do not
   duplicate provider capability/credential rules in UI without necessity.
4. All ordinary configuration writes must continue through the existing
   nonblocking configuration functions. Do not replace the configuration lock
   or session state mechanisms.
5. Keep translation keys, widget keys, callbacks, ordering, task restore,
   provider URLs, and packaging resource paths intact during moves.
6. Test pure modules directly. Migrate AST-based Main tests when their target
   functions move; keep coverage for cross-module translation keys and
   nonblocking writes. Do not add shim modules for the removed paths.

## Current boundaries

- Main owns the startup and settings-dialog lifecycle, composes the material
  and voice panels, applies restore payloads before widget rendering, and
  coordinates validation, task handoff, and status. The session module provides
  defaults and locale selection; startup recovery remains explicit.
- Main keeps the localized Streamlit dialog wrapper; the settings module
  owns tab composition, deep-link navigation, selected-provider state and
  save order. Keep the key-backup restore before rendering credential widgets
  so a rerun cannot overwrite imported values with old widget state.
- Provider settings use their own forms and the common provider presentation.
  Activation uses explicit callbacks. Selecting an endpoint does not test
  connectivity or submit a task. Existing placeholders, per-provider field
  defaults, and regional endpoint selection remain distinct.
- LoomLoom script quote, confirmation, remote polling and candidates belong to
  the script feature. A missing response can be retried with the same request
  ID, and a polling failure never clears a paid run's identity. Polling is
  allowed only when the effective account and endpoint match the submitted
  run's session-only digest; restoring the settings allows polling to resume.
  Local stop tracking is not remote cancellation.
- The LoomLoom video panel owns model discovery, narration-based scene advice,
  quote refresh and confirmation. Main revalidates the current quote when
  assembling the video request before handoff. Script and video bind quotes
  to the effective account and service endpoint; an endpoint change requires
  a fresh script quote and confirmation even if the token does not change.
  Provider execution, idempotency and billing remain in the application
  service and its task worker.
- The material panel composes source selection, local uploads and rendering
  settings in the existing order. Creation-time model controls, estimates and
  charge confirmation stay provider-specific. Settings owns the credential,
  endpoint and model forms, and task admission uses the same existing consent
  scopes as the creation panel. Main supplies only readiness, settings
  navigation and busy-state coordination for this panel.
- The audio panel owns provider/catalog controls, the active voice, background
  music, and playback placement. The preview module owns cache identity,
  synthesis and cleanup; generation checks the same fingerprint before reusing
  a complete preview. The VoxCPM panel owns reference/delivery audio,
  transcript validation, and resets used by history restore.
- Generation checks provider requirements and paid confirmation before
  staging local data. The submission module saves settings, stages files,
  and calls the existing worker once. A backend deduplication response
  becomes the task tracked by the page; a paid quote is cleared only
  after handoff. Status failures keep the Generate button disabled rather
  than assuming the task has ended. The status fragment stops at the same
  terminal states as the previous entry point.
- Narration duration matching only uses a valid full preview from the same
  script, provider, voice and rate; the local duration estimate does not contact
  a provider. Audio staging owns atomic task-audio writes and material upload
  rollback. Task output controls do not own restoration or panel lifetime.
  Task history, restoration, deletion, playback and deferred downloads
  derive the task directory from its ID, check both the supplied and resolved
  path, and recheck ownership when a deferred download runs. A failed delete
  keeps persisted state so the operation can be retried.

## Local verification

```sh
uv sync --locked --group dev
uv run --no-sync python -m compileall -q app webui test
uv run --no-sync ruff check app webui test
uv run --no-sync pytest -q
uv build
```

For browser changes, install the Chromium version pinned in CI. Use native
FFmpeg and ffprobe to exercise real media rendering:

```sh
uv run --locked --with playwright==1.57.0 python -m playwright install chromium
MPT_BROWSER_TESTS=1 MPT_FULL_WEBUI_BROWSER_TESTS=1 \
  uv run --locked --with playwright==1.57.0 python -m pytest -q test/browser
```

The local-media journey uploads a clip, narration and music, renders and
downloads the MP4, and restores the task from history. Use a clean test
profile and keep default verification offline. Real Provider availability,
billing and native desktop behavior are separate validation scopes.
