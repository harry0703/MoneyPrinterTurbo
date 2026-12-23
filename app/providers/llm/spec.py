from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True, slots=True)
class LLMProviderField:
    """描述 Provider 除 API Key、Base URL、模型名之外的额外配置字段。"""

    config_suffix: str
    label_key: str
    required: bool = False
    secret: bool = False
    default_value: str = ""


@dataclass(frozen=True, slots=True)
class LLMProviderEndpoint:
    """描述同一 Provider 在不同服务区域使用的配套入口和 API 地址。"""

    endpoint_id: str
    default_label: str
    base_url: str
    api_key_url: str
    model_docs_url: str = ""


@dataclass(frozen=True, slots=True)
class LLMProviderSpec:
    """
    LLM Provider 的集中声明。

    这里集中保存跨 WebUI、配置加载和服务调用都会使用的稳定元数据，包括默认
    展示名称和 locale key，但不保存具体翻译文案，也不实现 API 请求。这样
    Provider 的“是什么”由 Registry 维护，“怎么调用”仍由服务层适配器负责。
    """

    provider_id: str
    default_label: str
    adapter: str = "openai_compatible"
    api_key_url: str = ""
    default_model: str = ""
    default_base_url: str = ""
    model_docs_url: str = ""
    requires_api_key: bool = True
    requires_model_name: bool = True
    requires_base_url: bool = True
    show_api_key: bool = True
    show_base_url: bool = True
    deprecated_models: tuple[str, ...] = ()
    # 为 True 时，deprecated_models 只在使用 Provider 官方主机（含 Base URL
    # 留空）时迁移；自定义网关可能仍提供这些模型，保留用户填写的模型 ID。
    deprecated_models_default_host_only: bool = False
    deprecated_base_urls: tuple[str, ...] = ()
    # 随每个请求发送的固定请求头（例如网关的应用归属信息），不包含凭证。
    request_headers: tuple[tuple[str, str], ...] = ()
    extra_fields: tuple[LLMProviderField, ...] = ()
    service_endpoints: tuple[LLMProviderEndpoint, ...] = ()
    default_service_endpoint_id: str = ""
    international_service_endpoint_id: str = ""
    # 只有状态码和服务商错误码都匹配时，才停止文案生成层的重试。
    non_retryable_errors: tuple[tuple[int, str], ...] = ()

    @property
    def label_key(self) -> str:
        return f"llm_provider_label.{self.provider_id}"

    @property
    def tips_key(self) -> str:
        return f"llm_provider_tips.{self.provider_id}"

    @property
    def endpoint_selector_label_key(self) -> str:
        return f"llm_provider_endpoint_selector.{self.provider_id}"

    @property
    def endpoint_selector_help_key(self) -> str:
        return f"llm_provider_endpoint_selector_help.{self.provider_id}"

    @property
    def authentication_error_key(self) -> str:
        return f"llm_provider_authentication_error.{self.provider_id}"

    def endpoint_label_key(self, endpoint_id: str) -> str:
        return f"llm_provider_endpoint.{self.provider_id}.{endpoint_id}"

    def config_key(self, suffix: str) -> str:
        return f"{self.provider_id}_{suffix}"

    def resolve_model_name(
        self, configured_model: str | None, configured_base_url: str | None = None
    ) -> str:
        """Resolve a display/default value without breaking on malformed TOML."""
        model_name = _stored_text(configured_model)
        if not model_name:
            return self.default_model
        if model_name in self.deprecated_models and (
            not self.deprecated_models_default_host_only
            or self.uses_default_host(configured_base_url)
        ):
            return self.default_model
        return model_name

    def uses_default_host(self, configured_base_url: str | None) -> bool:
        """Base URL（留空时取默认值）是否指向 Provider 官方 Base URL 的主机。"""
        default_host = urlparse(self.effective_default_base_url).hostname
        host = urlparse(self.resolve_base_url(configured_base_url)).hostname
        return bool(default_host) and host == default_host

    def request_headers_for(self, base_url: str | None) -> dict[str, str]:
        """固定请求头（如应用归属信息）只发送给 Provider 官方主机，不发给自定义网关。"""
        if not self.request_headers or not self.uses_default_host(base_url):
            return {}
        return dict(self.request_headers)

    def resolve_base_url(self, configured_base_url: str | None) -> str:
        """解析 Base URL，并将已经停用的历史地址迁移到当前默认值。"""
        base_url = _stored_text(configured_base_url)
        deprecated_urls = {url.rstrip("/") for url in self.deprecated_base_urls}
        if not base_url or base_url.rstrip("/") in deprecated_urls:
            return self.effective_default_base_url
        return base_url

    def get_service_endpoint(self, endpoint_id: str) -> LLMProviderEndpoint | None:
        """按稳定 ID 获取服务区域，避免业务逻辑依赖可变化的推广链接。"""
        return next(
            (
                endpoint
                for endpoint in self.service_endpoints
                if endpoint.endpoint_id == endpoint_id
            ),
            None,
        )

    @property
    def default_service_endpoint(self) -> LLMProviderEndpoint | None:
        """返回 Provider 声明的默认服务区域。"""
        return self.get_service_endpoint(self.default_service_endpoint_id)

    @property
    def international_service_endpoint(self) -> LLMProviderEndpoint | None:
        """返回 Provider 声明的国际服务区域。"""
        return self.get_service_endpoint(self.international_service_endpoint_id)

    @property
    def effective_default_base_url(self) -> str:
        """优先从默认服务区域读取 Base URL，普通 Provider 仍使用原字段。"""
        endpoint = self.default_service_endpoint
        return endpoint.base_url if endpoint else self.default_base_url

    def preferred_service_endpoint(
        self, *, prefer_international: bool
    ) -> LLMProviderEndpoint | None:
        """根据界面区域返回首选入口，缺少国际入口时安全回退默认入口。"""
        if prefer_international and self.international_service_endpoint:
            return self.international_service_endpoint
        return self.default_service_endpoint

    def effective_api_key_url(self, *, prefer_international: bool = False) -> str:
        """统一解析 API Key 申请入口，避免 Endpoint Provider 重复维护链接。"""
        endpoint = self.preferred_service_endpoint(
            prefer_international=prefer_international
        )
        return endpoint.api_key_url if endpoint else self.api_key_url

    def effective_model_docs_url(self, *, prefer_international: bool = False) -> str:
        """统一解析模型列表与文档入口，避免 Endpoint Provider 重复维护链接。"""
        endpoint = self.preferred_service_endpoint(
            prefer_international=prefer_international
        )
        return endpoint.model_docs_url if endpoint and endpoint.model_docs_url else self.model_docs_url

    def find_service_endpoint(
        self, configured_base_url: str | None
    ) -> LLMProviderEndpoint | None:
        """根据已保存的 Base URL 识别 Provider 的标准服务区域。"""
        normalized_url = _stored_text(configured_base_url).rstrip("/")
        if not normalized_url:
            return None
        return next(
            (
                endpoint
                for endpoint in self.service_endpoints
                if endpoint.base_url.rstrip("/") == normalized_url
            ),
            None,
        )

    def select_service_endpoint(
        self,
        configured_base_url: str | None,
        *,
        has_api_key: bool,
        prefer_international: bool,
    ) -> LLMProviderEndpoint | None:
        """
        选择 WebUI 应展示的标准服务区域。

        已明确保存的标准地址优先；未知地址保留为自定义。历史配置可能只有
        API Key 而没有 Base URL，这类用户继续使用 Registry 默认区域，避免
        升级后因界面语言不同而切换服务。只有全新配置才根据界面语言选择
        国际入口。
        """
        configured_url = _stored_text(configured_base_url)
        if configured_url:
            return self.find_service_endpoint(configured_url)

        default_endpoint = self.default_service_endpoint
        if has_api_key or not prefer_international:
            return default_endpoint

        return self.preferred_service_endpoint(
            prefer_international=prefer_international
        )


def _stored_text(value: object) -> str:
    # Callers rendering local settings should tolerate valid TOML with an
    # unexpected value type. Request dispatch validates the raw fields first.
    return value.strip() if isinstance(value, str) else ""
