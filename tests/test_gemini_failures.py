"""Exercise the real Google SDK retry policy using an in-memory HTTP transport."""

import unittest
from unittest.mock import patch

import httpx
from google import genai
from google.genai import errors

from model_config import create_model_factory, safe_error_message


class GeminiFailureTests(unittest.TestCase):
    @patch.dict("os.environ", {"GEMINI_API_KEY": "fake-test-key"}, clear=True)
    def make_request(self, statuses):
        self.requests = []

        def respond(request):
            self.requests.append(request.content)
            status = statuses[min(len(self.requests) - 1, len(statuses) - 1)]
            if status == 200:
                body = {"candidates": [{"content": {"role": "model", "parts": [{"text": "OK"}]},
                                         "finishReason": "STOP"}]}
            else:
                body = {"error": {"code": status, "message": "Synthetic API error"}}
            return httpx.Response(status, json=body)

        model = create_model_factory("gemini")()
        options = model.client_args["http_options"].copy()
        # Test the same retry count/status policy without delays between fake responses.
        options["retry_options"] = {**options["retry_options"], "initial_delay": 0, "max_delay": 0, "jitter": 0}
        with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
            options["httpx_client"] = transport
            with genai.Client(api_key="fake-test-key", http_options=options) as client:
                return client.models.generate_content(model=model.config["model_id"], contents="Reply OK")

    def test_deadline_error_is_retried_and_recovers(self):
        response = self.make_request([504, 200])
        self.assertEqual(response.text, "OK")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0], self.requests[1])

    def test_unavailable_error_stops_after_the_attempt_budget(self):
        with self.assertRaises(errors.ServerError):
            self.make_request([503])
        self.assertEqual(len(self.requests), 3)

    def test_invalid_request_is_not_retried(self):
        with self.assertRaises(errors.ClientError):
            self.make_request([400])
        self.assertEqual(len(self.requests), 1)

    def test_wrapped_deadline_error_has_a_readable_message(self):
        cause = errors.ServerError(504, {"error": {"code": 504, "message": "Deadline expired"}})
        wrapped = RuntimeError("Agent failed")
        wrapped.__cause__ = cause
        message = safe_error_message(wrapped)
        self.assertIn("too long", message)
        self.assertIn("try", message)
        self.assertNotIn("Deadline expired", message)

    def test_http_client_timeout_has_a_readable_message(self):
        self.assertIn("too long", safe_error_message(httpx.ReadTimeout("Read timed out")))
