# Provider 架构

MoneyPrinterTurbo 按协议和功能划分 Provider。同一协议复用已有适配器，不重复实现请求、重试或错误处理。具体接入步骤见 [Provider 贡献指南](provider-contribution-guide.md)。

## 模块边界

| 功能 | 模块 | 职责 |
| --- | --- | --- |
| LLM 声明 | `app/providers/llm/definitions/`、`app/providers/llm/spec.py` | 声明 ID、认证方式、模型和端点默认值。 |
| LLM 注册与请求 | `app/models/llm_provider.py`、`app/providers/llm/adapters/`、`app/services/llm.py` | 注册顺序和分类、协议适配、生成流程。 |
| 配音 | `app/providers/tts/`、`app/services/voice.py` | 音色目录、合成和调度，保留各服务对音色、语速与格式的差异。 |
| 素材 | `app/providers/material/`、`app/services/material.py` | 声明来源、搜索或下载、按需生成和素材调度；有专属协议的付费服务保留独立模块。 |
| WebUI | `webui/settings/`、`webui/features/` | 展示能力、检查配置、收集确认并提交任务，不重复实现协议。 |

注册表显式声明受支持的 Provider。显示名称可翻译，Provider ID 和音色 ID 不能用显示名称替代。模块导入不应联网或创建 SDK 客户端。其他界面约束见 [WebUI 架构](webui-architecture.md)。

## 数据和配置契约

- **LLM**：适配器负责请求及响应格式、超时和资源关闭。空响应、不完整响应或未知适配器应明确失败。WebUI 展示 Registry 默认值，但不把未修改的默认值写成用户覆盖。
- **TTS**：目录加载失败与成功返回空列表不是一回事。不要把残缺数据当成完整目录。保存稳定音色 ID，单独处理显示名、语言和能力，发布合成文件前检查实际媒体。
- **素材**：返回现有的 `MaterialInfo` 契约，以实际媒体时长为准。历史记录只保存可公开的来源信息，不保存请求凭据或签名地址。
- **凭据**：按 Provider 规则解析配置和环境变量。示例配置只提供空值或占位符；项目文件、任务历史、日志及测试夹具不得包含真实密钥。
- **未知或已移除的 Provider**：明确提示不可用，不把请求发给另一家服务。仍使用 iFlytek Spark 或 Y-API 的用户，需要主动选择受支持的 LLM Provider。

## 付费请求与验证

提交前完成本地校验。需要费用确认的流程，应使用与确认一致的账号、端点、模型及输入。若提交结果不确定，保留已有任务 ID 并查询该任务，不自动另建付费任务。按需生成只请求满足实际所需时长的素材，并验证结果媒体。

默认测试使用本地或模拟服务。先运行 Provider 契约与分发测试，再运行 CI。改动设置、媒体处理或发行资源时，还应验证 WebUI、原生媒体处理与打包。真实服务验证与离线测试分开记录。
