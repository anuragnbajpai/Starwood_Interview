import os
import unittest
from unittest.mock import Mock, patch

from ollama import ResponseError
from strands.models.ollama import OllamaModel

from app import SupportApplication
from model_config import check_local_model, create_model_factory


class ModelConfigurationTests(unittest.TestCase):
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
