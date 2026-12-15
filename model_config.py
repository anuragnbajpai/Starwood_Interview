"""Choose local Ollama inference by default; Bedrock is an explicit option."""

import os
from collections.abc import Callable


DEFAULT_LOCAL_MODEL = "gemma4:e2b"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"


def create_model_factory(provider: str | None = None, model_id: str | None = None,
                         host: str | None = None, region: str | None = None) -> Callable:
    provider = provider or os.getenv("STRANDS_PROVIDER", "ollama")
    model_id = model_id or os.getenv("STRANDS_MODEL_ID")
    if provider == "ollama":
        from strands.models.ollama import OllamaModel

        return lambda: OllamaModel(
            host=host or os.getenv("OLLAMA_HOST", DEFAULT_OLLAMA_HOST),
            model_id=model_id or DEFAULT_LOCAL_MODEL,
            temperature=0, max_tokens=1024, keep_alive="10m",
            options={"num_ctx": 8192}, additional_args={"think": False},
            ollama_client_args={"timeout": 300.0},
        )
    if provider == "bedrock":
        from strands.models import BedrockModel

        options = {"model_id": model_id} if model_id else {}
        return lambda: BedrockModel(
            region_name=region or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1",
            max_tokens=2048, **options,
        )
    raise ValueError(f"Unsupported model provider: {provider}. Choose ollama or bedrock.")


def check_local_model(host: str, model_id: str) -> None:
    """Fail before starting a chat when the local server or model is unavailable."""
    from ollama import Client, ResponseError

    try:
        details = Client(host=host, timeout=5).show(model_id)
    except ResponseError as exc:
        if exc.status_code == 404:
            raise ValueError(f"Local model {model_id!r} is missing. Run: ollama pull {model_id}") from None
        raise ValueError(f"Ollama could not inspect the local model: {exc.error}") from None
    except (ConnectionError, OSError) as exc:
        raise ValueError(f"Cannot connect to Ollama at {host}. Start it with 'ollama serve'.") from exc
    if "tools" not in (details.capabilities or []):
        raise ValueError(f"Local model {model_id!r} does not support tool calling. Choose a model with tools support.")
