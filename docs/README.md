# MoneyPrinterTurbo documentation

Start with the project README for setup and basic usage: [简体中文](../README.md) · [English](../README-en.md) · [日本語](../README-ja.md).

## Use and configure

- [ChatGPT OAuth provider](chatgpt-provider.md)
- [OpenAI Codex provider](codex-provider.md)
- [PixelDojo local image and video materials](pixeldojo.md)
- [Magic Hour local image and video materials](magic-hour.md)
- [Docker configuration](docker-config-note.md)
- [诊断日志 / Diagnostic logging (简体中文)](diagnostic-logging.md)
- [Editable local video projects](video-projects.md)
- [API artifact metadata](artifact-metadata.md)

## Contribute

- [Instructions for AI coding agents](../AGENTS.md)
- [WebUI architecture](development/webui-architecture.md)
- [Provider architecture](development/provider-architecture.md)
- [Provider contribution guide](development/provider-contribution-guide.md)

## Package and release

- [打包与 PyPI 发布 / Packaging and PyPI release (简体中文)](packaging.md)
- [PyPI package description](pypi-description.md)

## Examples and integrations

- [MoneyPrinterTurbo notebook](MoneyPrinterTurbo.ipynb)
- [Local image server](local-image-server/README.md)
- [AI agent skill for generating videos](skill/SKILL.md)
- LoomLoom workflow templates: [AI video materials](loomloom/moneyprinterturbo-ai-video-materials.template.json), [script candidates](loomloom/moneyprinterturbo-script-candidates.template.json)
- [Voice list](voice-list.txt)

## Documentation conventions

- Use English for new contributor and architecture docs. Prioritize English and Simplified Chinese for setup, configuration, and troubleshooting. Keep existing translations.
- Use lowercase, hyphen-separated names for new topic pages, such as `diagnostic-logging.md`. For separate translations, use a language suffix such as `.zh-CN.md` and link the versions to each other.
- Add new guides to this index. Check README links, CI and packaging references, and public installation URLs before moving a file.
