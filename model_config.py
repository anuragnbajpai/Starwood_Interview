"""Configure Strands model providers from environment variables or project .env."""

import os
from collections.abc import Callable
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parent / ".env", override=False)


DEFAULT_LOCAL_MODEL = "gemma4:e2b"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


def default_model_id(provider: str) -> str | None:
    return {"ollama": DEFAULT_LOCAL_MODEL, "gemini": DEFAULT_GEMINI_MODEL}.get(provider)


def safe_error_message(error: Exception) -> str:
    message = str(error)
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        credential = os.getenv(name)
        if credential:
            message = message.replace(credential, "[REDACTED]")
    return message


def create_model_factory(provider: str | None = None, model_id: str | None = None,
                         host: str | None = None, region: str | None = None) -> Callable:
    provider = provider or os.getenv("STRANDS_PROVIDER", "ollama")
    model_id = model_id or os.getenv("STRANDS_MODEL_ID")
    if provider == "gemini":
        from strands.models.gemini import GeminiModel

        credential = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not credential:
            raise ValueError("Set GEMINI_API_KEY in the project .env file or environment to use Gemini.")
        return lambda: GeminiModel(
            model_id=model_id or DEFAULT_GEMINI_MODEL,
            client_args={"api_key": credential, "http_options": {"timeout": 60000}},
            params={"temperature": 0, "max_output_tokens": 4096},
        )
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
    raise ValueError(f"Unsupported model provider: {provider}. Choose gemini, ollama, or bedrock.")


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
