# Provider contribution guide

This guide describes the current implementation, not a plugin SDK. Keep changes limited to the provider being added. The [architecture design](provider-architecture.md) explains the rationale.

## Choose the smallest integration

| Type | Reference | Required integration |
| --- | --- | --- |
| OpenAI-compatible LLM | `app/providers/llm/definitions/deepseek.py` | Add a definition and register its PROVIDER with the appropriate category (`official`, `account`, `gateway`, `local`) in `app/models/llm_provider.py`; add configuration and UI/help translations as needed. Reuse the existing adapter. |
| Different LLM protocol | `app/providers/llm/adapters/qwen.py` | Add a definition, implement the protocol in an adapter, and wire explicit dispatch. |
| TTS | `app/providers/tts/elevenlabs.py`, `self_hosted.py` | Implement the catalog and synthesis, register the spec in `registry.py` and the real synthesis callable in `app/services/voice.py:SYNTHESIZERS`; add necessary settings and catalog selection wiring in WebUI. |
| Stock video | `app/providers/material/pexels.py` | Add a search module, declare the source in `app/providers/material/registry.py`, wire stock dispatch in `app/services/material.py`, and add configuration readiness and localized settings. |
| Paid video | `app/services/hiapi_video.py`, `modelflare_video.py` | Declare the source in `app/providers/material/registry.py` and add provider-specific submission, polling, validated download, dispatch, preflight and recovery. Reuse existing on-demand orchestration when contracts match. |

Do not create a new adapter for a different brand using an already supported protocol. Do not add dynamic discovery, plugin loading, generic base classes, or legacy import shims merely for a contribution. Use stable provider IDs; never use translated labels as identity. LLM ordering and category are declared together in the registry; do not add a separate WebUI provider-ID classification list.

## Contracts

- LLM definitions contain metadata only. Declare the real wire protocol, model defaults, base URL, and authentication requirements. Reject unknown adapters. Close transports on success and failure; propagate empty, incomplete, and invalid responses as errors rather than inventing text.
- TTS: persisted voice IDs are opaque and provider-qualified where applicable. Keep display labels, gender, locale, style and provider model separate from the wire ID. A remote catalog returns a complete list (including an empty list) or an explicit failure (`None` or provider-specific exception according to the existing entry point). Do not publish partial catalogs as complete. Do not change saved voice selections because of a transient failure. Audio publication must validate actual media and must not replace a previously valid output on failure.
- Material: return the existing `MaterialInfo` contract; use the actual measured duration and preserve provider-specific remote IDs. Source records must be restricted to public metadata; no authorization headers, tokens, signed URLs or arbitrary response payloads. Unknown sources fail explicitly.
- Configuration readiness is a local check, not a remote authentication test. Required fields and credential precedence must agree with runtime behavior. Preserve existing config field names unless a documented, tested migration is necessary.
- If TTS needs a new configuration section, load it through `app/config/config.py` and declare the fields used by readiness in the TTS spec. Verify the settings form, voice catalog, main selector and synthesis with the same saved voice.
- Registry modules must not import Streamlit, perform remote calls, or create SDK clients at import time. UI is responsible for presentation and interaction; the service is responsible for orchestration; the provider is responsible for its protocol.

## Paid requests

1. Validate known configuration, model, aspect, prompt constraints and other local requirements before spending credits. Where the UI requires charge confirmation, bind it to the same effective account/model/endpoint and reject a stale confirmation or use the confirmed immutable settings.
2. Once a submission may have reached the provider, never automatically create another paid task for that ambiguous outcome. Poll/download an existing ID; retain it in errors and task state, even if a later operation fails. Only retry submission when rejection or non-acceptance is proven under the provider's documented contract.
3. On-demand generation must stop as soon as the clips cover the required duration at the renderer's effective playback speed. Invalid result media must stop further purchases if the paid outcome cannot be safely recovered. Validate the downloaded media as well as the remote task status.
4. Use bounded request and polling timeouts, safe resource cleanup, and no automatic cross-origin credential forwarding. Do not expose keys, tokens, signed download URLs or raw sensitive response bodies in logs, state, or error messages.
5. Never include real credentials in PRs, fixtures, logs or CI. Default tests are offline; live paid smoke tests require explicit opt-in, known costs, minimal supported parameters and no blind retries.

## Pull request checklist

- [ ] Stable ID registered once; all supported entry points agree with registry and declared capabilities. Update the relevant dispatch/readiness contract fixture when adding or removing a provider.
- [ ] Example config, required fields, default model and help text match actual behavior.
- [ ] No UI or network side effects in definitions; no unnecessary abstractions.
- [ ] Offline tests cover successful requests, invalid input, failures, resource cleanup and secret-safe errors.
- [ ] Paid providers additionally cover ambiguous submission, polling/download failure, remote ID retention, and stop-on-coverage.
- [ ] TTS changes cover identity, directory states, saved selection and audio validity; LLM changes cover empty/truncated responses.
- [ ] If removing a provider, remove its declaration, dispatch, settings, help and dedicated tests; adjust expected registry ordering/count intentionally. Do not silently substitute another provider for a historic task.
- [ ] Relevant pytest tests and full CI pass; browser tests and packaged assets are checked when UI/resources change.
- [ ] Any live test is separately recorded with provider, model, result and sanitized failure category, never the credentials.

## Existing offline test entry points

- `test/services/test_llm_provider_modules.py`, `test/services/test_llm_adapter_dispatch.py`
- `test/test_tts_providers.py`, `test/services/test_qualified_voice_identity.py`
- `test/services/test_material_registry.py`, `test/services/test_settings_providers.py`
- `test/services/test_webui_i18n.py` and relevant provider-specific tests

Run the relevant tests first, then the project's CI suite. The existing tests intentionally assert some product ordering and exact registry sets; update them deliberately when adding or removing a provider, not by weakening assertions. The current architecture still requires explicit integration at several entry points for TTS and material providers; this is intentional rather than claiming one-file plugin support.
