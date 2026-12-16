import os
import unittest
from unittest.mock import Mock, patch

from ollama import ResponseError
from strands.models.ollama import OllamaModel
from strands.models.gemini import GeminiModel

from app import SupportApplication
from model_config import DEFAULT_GEMINI_MODEL, check_local_model, create_model_factory, safe_error_message


class ModelConfigurationTests(unittest.TestCase):
    @patch.dict(os.environ, {"STRANDS_PROVIDER": "gemini", "GEMINI_API_KEY": "fake-test-key"}, clear=True)
    def test_configured_application_uses_gemini_for_all_agents(self):
        with patch("strands.models.ollama.OllamaModel", side_effect=AssertionError("Ollama must not be used")):
            application = SupportApplication("alice.chen@example.com")
        for agent in (application.query_rewriter, application.orchestrator,
                      application.return_agent, application.query_agent):
            self.assertIsInstance(agent.model, GeminiModel)
            self.assertEqual(agent.model.config["model_id"], DEFAULT_GEMINI_MODEL)
            self.assertEqual(agent.model.client_args["api_key"], "fake-test-key")

    @patch.dict(os.environ, {}, clear=True)
    def test_gemini_without_key_explains_required_setting(self):
        with self.assertRaisesRegex(ValueError, "GEMINI_API_KEY"):
            create_model_factory("gemini")

    @patch.dict(os.environ, {"GOOGLE_API_KEY": "fake-google-key"}, clear=True)
    def test_gemini_accepts_google_key_and_explicit_model_override(self):
        model = create_model_factory("gemini", "gemini-3.8-flash")()
        self.assertEqual(model.config["model_id"], "gemini-3.8-flash")
        self.assertEqual(model.client_args["api_key"], "fake-google-key")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "fake-primary", "GOOGLE_API_KEY": "fake-secondary"}, clear=True)
    def test_gemini_prefers_explicit_gemini_key(self):
        self.assertEqual(create_model_factory("gemini")().client_args["api_key"], "fake-primary")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key"}, clear=True)
    def test_errors_do_not_print_the_api_key(self):
        self.assertEqual(safe_error_message(ValueError("request failed with fake-test-key")),
                         "request failed with [REDACTED]")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key", "GEMINI_TIMEOUT_MS": "180000",
                             "GEMINI_RETRY_ATTEMPTS": "2"}, clear=True)
    def test_gemini_timeout_and_retry_budget_are_configurable(self):
        options = create_model_factory("gemini")().client_args["http_options"]
        self.assertEqual(options["timeout"], 180000)
        self.assertEqual(options["retry_options"]["attempts"], 2)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key", "GEMINI_TIMEOUT_MS": "0"}, clear=True)
    def test_invalid_gemini_timeout_is_rejected_at_startup(self):
        with self.assertRaisesRegex(ValueError, "positive integers"):
            create_model_factory("gemini")

    @patch.dict(os.environ, {}, clear=True)
    def test_default_application_uses_local_models_without_aws(self):
        with patch("strands.models.BedrockModel", side_effect=AssertionError("AWS must not be used")):
            application = SupportApplication("alice.chen@example.com")
        for agent in (application.query_rewriter, application.orchestrator,
                      application.return_agent, application.query_agent):
            self.assertIsInstance(agent.model, OllamaModel)
            self.assertEqual(agent.model.host, "http://127.0.0.1:11434")

    @patch.dict(os.environ, {"STRANDS_MODEL_ID": "qwen3:4b", "OLLAMA_HOST": "http://127.0.0.1:11435"})
    def test_local_environment_and_explicit_overrides(self):
        configured = create_model_factory(provider="ollama")()
        self.assertEqual(configured.config["model_id"], "qwen3:4b")
        self.assertEqual(configured.host, "http://127.0.0.1:11435")
        override = create_model_factory("ollama", "gemma4:e2b", "http://127.0.0.1:11434")()
        self.assertEqual(override.config["model_id"], "gemma4:e2b")
        self.assertEqual(override.host, "http://127.0.0.1:11434")

    def test_unknown_provider_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsupported model provider"):
            create_model_factory(provider="unknown")

    @patch("ollama.Client")
    def test_startup_explains_how_to_start_missing_server(self, client):
        client.return_value.show.side_effect = ConnectionError("Connection refused")
        with self.assertRaisesRegex(ValueError, "ollama serve"):
            check_local_model("http://127.0.0.1:11434", "gemma4:e2b")

    @patch("ollama.Client")
    def test_startup_explains_how_to_download_missing_model(self, client):
        client.return_value.show.side_effect = ResponseError("Model not found", status_code=404)
        with self.assertRaisesRegex(ValueError, "ollama pull gemma4:e2b"):
            check_local_model("http://127.0.0.1:11434", "gemma4:e2b")

    @patch("ollama.Client")
    def test_startup_requires_tool_calling(self, client):
        client.return_value.show.return_value = Mock(capabilities=["completion"])
        with self.assertRaisesRegex(ValueError, "does not support tool calling"):
            check_local_model("http://127.0.0.1:11434", "test-model")
        client.return_value.show.return_value = Mock(capabilities=["completion", "tools"])
        check_local_model("http://127.0.0.1:11434", "test-model")


if __name__ == "__main__":
    unittest.main()
