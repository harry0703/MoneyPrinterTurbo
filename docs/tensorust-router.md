# Tensorust router

Optional, off by default. Before each LLM request (script, search terms, social
metadata), the [Tensorust router](https://router.tensorust.com) picks the candidate
model predicted to keep answer quality at the lowest list price. The request then goes
to that provider with the key already set for it in `config.toml`.

```toml
llm_provider = "openai"
openai_api_key = "sk-..."
openai_model_name = "gpt-5.4"
deepseek_api_key = "sk-..."

tensorust_router_models = ["openai:gpt-5.4-mini", "deepseek:deepseek-v4-flash"]
tensorust_router_api_key = ""
```

- Each entry is `<llm_provider>:<model_name>` for a provider configured in `config.toml`.
  The configured `llm_provider` and its model are always a candidate.
- Only the prompt text and the model names go to the router. Provider keys stay local.
- If the router is unreachable, the request uses the configured provider.
  Model names the router knows: https://router.tensorust.com/v1/models
- **Test LLM Connection** always tests the configured provider.

## Price

- Without `tensorust_router_api_key`: free, rate-limited demo.
- With a key: 20% of the measured savings, that is the configured model's list price
  minus the routed model's list price on the tokens each response used. No savings, no
  fee. Token usage is reported for Chat Completions providers; other providers are
  routed without a fee.

How the router scores models, with its held-out benchmark:
https://router.tensorust.com/v1/benchmark
