from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "azure",
    "Azure OpenAI",
    adapter="azure",
    api_key_url=(
        "https://portal.azure.com/#view/"
        "Microsoft_Azure_ProjectOxford/CognitiveServicesHub/~/OpenAI"
    ),
    default_model="gpt-35-turbo",
)
