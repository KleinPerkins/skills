from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError


SCRIPT = Path(__file__).resolve().parents[1] / "model-routing/provider-gateway.py"
spec = spec_from_file_location("factory_provider_gateway", SCRIPT)
gateway = module_from_spec(spec)
sys.modules[spec.name] = gateway
spec.loader.exec_module(gateway)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.packet = {
            "model": gateway.ROUTE_MODEL,
            "store": False,
            "stream": True,
            "input": [
                {"role": "user", "content": "synthetic input"},
                {"type": "reasoning", "encrypted_content": "codex-only"},
                {"type": "function_call", "call_id": "call_1", "name": "Check", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "call_1", "output": "fixture"},
            ],
        }

    def test_codex_success_uses_one_attempt(self):
        calls = []
        expected = gateway.Reply(200, "text/event-stream", b"codex")
        def attempt(provider, packet):
            calls.append((provider, packet))
            return expected
        self.assertEqual(gateway.route(self.packet, attempt), ("codex", expected))
        self.assertEqual(calls, [("codex", self.packet)])

    def test_primary_error_replays_the_same_packet_once(self):
        calls = []
        expected = gateway.Reply(200, "text/event-stream", b"deepseek")
        def attempt(provider, packet):
            calls.append((provider, packet))
            if provider == "codex":
                raise gateway.ProviderUnavailable("synthetic unavailable")
            return expected
        self.assertEqual(gateway.route(self.packet, attempt), ("deepseek", expected))
        self.assertEqual(calls, [("codex", self.packet), ("deepseek", self.packet)])

    def test_credentials_and_model_ids_are_distinct(self):
        attempts = []
        def open_request(request, **_options):
            attempts.append((request.full_url, request.get_header("Authorization"), json.loads(request.data)))
            if len(attempts) == 1:
                raise HTTPError(request.full_url, 503, "fixture", {}, BytesIO(b""))
            raise HTTPError(request.full_url, 400, "fixture", {}, BytesIO(b""))
        with patch.object(gateway, "keychain_password", side_effect=("fixture-openai", "fixture-deepseek")) as key:
            with patch.object(gateway.OPENER, "open", side_effect=open_request):
                provider, result = gateway.route(self.packet)
        self.assertEqual((provider, result.status), ("deepseek", 400))
        self.assertEqual([item.args[0] for item in key.call_args_list],
                         ["dev.factory-routing.openai", "dev.factory-routing.deepseek"])
        self.assertEqual([item[0] for item in attempts],
                         ["https://api.openai.com/v1/responses", "https://api.deepseek.com/responses"])
        self.assertEqual([item[1] for item in attempts], ["Bearer fixture-openai", "Bearer fixture-deepseek"])
        self.assertEqual([item[2]["model"] for item in attempts], [gateway.ROUTE_MODEL, "deepseek-flash"])
        self.assertEqual(attempts[0][2]["input"], self.packet["input"])
        self.assertEqual(attempts[1][2]["input"], [
            {**self.packet["input"][0], "type": "message"}, *self.packet["input"][2:]
        ])

    def test_deepseek_uses_a_portable_responses_packet(self):
        packet = {**self.packet, "prompt_cache_key": "codex-only",
                  "reasoning": {"effort": "xhigh", "summary": "auto"},
                  "tools": [{"type": "function", "name": "Check", "parameters": {"type": "object"}}]}
        request = gateway.provider_packet(packet, "deepseek-flash")
        self.assertNotIn("prompt_cache_key", request)
        self.assertEqual(request["reasoning"], {"effort": "max"})
        self.assertEqual(request["tools"], packet["tools"])
        self.assertTrue(request["stream"])
        with self.assertRaises(gateway.InvalidPacket):
            gateway.provider_packet({**packet, "tools": [{"type": "file_search"}]}, "deepseek-flash")

    def test_partial_provider_stream_is_discarded_before_failover(self):
        partial = b'data: {"type":"response.output_text.delta","delta":"incomplete"}\n\n'
        failed = b'data: {"type":"response.failed","response":{"error":{"code":"server_error"}}}\n\n'
        complete = b'data: {"type":"response.completed"}\n\n'
        def attempt(provider, _packet):
            upstream = BytesIO(partial + failed if provider == "codex" else complete)
            return gateway.Reply(200, "text/event-stream", gateway.read_stream(upstream))
        provider, response = gateway.route(self.packet, attempt)
        self.assertEqual(provider, "deepseek")
        self.assertEqual(response.body, complete)
        with self.assertRaises(gateway.ProviderUnavailable):
            gateway.read_stream(BytesIO(partial))

    def test_policy_decline_and_stateful_requests_do_not_fail_over(self):
        attempts = []
        declined = b'data: {"type":"error","code":"content_policy_violation"}\n\n'
        def attempt(provider, _packet):
            attempts.append(provider)
            gateway.read_stream(BytesIO(declined))
        provider, response = gateway.route(self.packet, attempt)
        self.assertEqual((provider, response.status), ("codex", 400))
        self.assertEqual(attempts, ["codex"])
        with patch.object(gateway, "keychain_password") as key:
            provider, response = gateway.route({**self.packet, "previous_response_id": "resp_remote"})
            key.assert_not_called()
        self.assertEqual((provider, response.status), ("codex", 400))

    def test_http_policy_decline_is_not_replayed_to_another_provider(self):
        body = BytesIO(b'{"error":{"code":"content_policy_violation"}}')
        forbidden = HTTPError(gateway.PROVIDERS["codex"][0], 403, "fixture", {}, body)
        with patch.object(gateway, "keychain_password", return_value="fixture-only") as key:
            with patch.object(gateway.OPENER, "open", side_effect=forbidden):
                provider, result = gateway.route(self.packet)
        self.assertEqual((provider, result.status), ("codex", 400))
        key.assert_called_once_with("dev.factory-routing.openai")

    def test_both_providers_unavailable_gives_bounded_failure(self):
        attempts = []
        def attempt(provider, _packet):
            attempts.append(provider)
            raise gateway.ProviderUnavailable("fixture")
        provider, response = gateway.route(self.packet, attempt)
        self.assertEqual((provider, response.status), ("unavailable", 503))
        self.assertEqual(attempts, ["codex", "deepseek"])

    def test_profile_model_uses_only_local_credential_helper(self):
        entry = gateway.model_config()
        self.assertEqual(entry["baseUrl"], "http://127.0.0.1:39261/v1")
        self.assertNotIn("apiKey", entry)
        self.assertIn("provider-gateway.py credential", entry["apiKeyHelper"])
        for request_id in (entry["id"], entry["model"]):
            packet = {**self.packet, "model": request_id}
            self.assertEqual(gateway.provider_packet(packet, gateway.ROUTE_MODEL)["model"], "gpt-5.3-codex")
            self.assertEqual(gateway.provider_packet(packet, "deepseek-flash")["model"], "deepseek-flash")

    def test_credential_retires_only_an_authenticated_previous_revision(self):
        previous = "1" * 64
        token = "2" * 64
        with TemporaryDirectory() as directory, patch.object(gateway, "STATE", Path(directory)):
            with patch.object(gateway, "read_token", return_value=token):
                with patch.object(gateway, "running_revision", side_effect=(previous, None, gateway.REVISION)):
                    with patch.object(gateway, "retire_revision") as retire:
                        with patch.object(gateway.subprocess, "Popen") as spawn:
                            self.assertEqual(gateway.ensure_credential(), token)
        retire.assert_called_once_with(token, previous)
        spawn.assert_called_once()


if __name__ == "__main__":
    unittest.main()
