import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import test_autosave

import autosave
import checkpoint_mcp


SESSION = test_autosave.SESSION
START = test_autosave.START


class CheckpointMCPTests(unittest.TestCase):
    setUp = test_autosave.AutosaveTests.setUp
    enable = test_autosave.AutosaveTests.enable
    start = test_autosave.AutosaveTests.start
    prompt = test_autosave.AutosaveTests.prompt
    stop = test_autosave.AutosaveTests.stop
    event = test_autosave.AutosaveTests.event

    def test_hook_session_id_drives_lookup_and_save_without_runtime_metadata(self):
        self.enable()
        autosave.configure_transport(self.cwd, "mcp")
        self.start()
        self.prompt()
        request = self.stop()
        other_session = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        self.event("sessionStart", sessionId=other_session, source="startup")
        self.event("userPromptSubmitted", sessionId=other_session,
                   prompt="Other session", timestamp=START + 3)
        self.event("agentStop", sessionId=other_session, stop_hook_active=False)

        session_id = request["reason"].split("\nsession_id: ", 1)[1]
        result = checkpoint_mcp.call_tool(self.cwd, {
            "name": "get_checkpoint_context",
            "arguments": {"session_id": session_id},
        })
        context = json.loads(result["content"][0]["text"])
        self.assertEqual(context["session_id"], SESSION)
        saved = checkpoint_mcp.call_tool(self.cwd, {
            "name": "save_checkpoint",
            "arguments": {
                "session_id": context["session_id"],
                "token": context["token"],
                "summary": "Saved using only the hook session ID.",
            },
        })
        content = Path(saved["content"][0]["text"]).read_text()
        self.assertIn(f"## Session {SESSION}", content)
        self.assertNotIn(f"## Session {other_session}", content)
        self.assertIsNone(autosave.read_state(self.cwd, other_session)["saved"])

    def test_stdio_round_trip_saves_once_and_reports_errors(self):
        self.enable()
        self.start()
        self.prompt()
        self.stop()
        token = autosave.read_state(self.cwd, SESSION)["turn"]
        arguments = {
            "session_id": SESSION, "token": token, "summary": "MCP progress."
        }
        messages = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {
                "name": "save_checkpoint", "arguments": arguments,
            }},
            {"id": 4, "method": "tools/call", "params": {
                "name": "save_checkpoint", "arguments": arguments,
            }},
            {"id": 5, "method": "tools/call", "params": {
                "name": "save_checkpoint",
                "arguments": dict(arguments, output_path="/tmp/not-allowed"),
            }},
        ]
        result = subprocess.run(
            [sys.executable, "-B", str(Path(checkpoint_mcp.__file__)),
             "--cwd", str(self.cwd)],
            input="".join(json.dumps(dict(message, jsonrpc="2.0")) + "\n"
                          for message in messages),
            env=dict(os.environ, HOME=str(self.home)),
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(result.stderr, "")
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([response["id"] for response in responses], [1, 2, 3, 4, 5])
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(
            [tool["name"] for tool in responses[1]["result"]["tools"]],
            ["get_checkpoint_context", "save_checkpoint", "get_settings"],
        )
        destination = Path(responses[2]["result"]["content"][0]["text"])
        self.assertIn("MCP progress.", destination.read_text())
        self.assertEqual(destination.read_text().count(f"## Session {SESSION}"), 1)
        self.assertEqual(responses[2]["result"], responses[3]["result"])
        self.assertTrue(responses[4]["result"]["isError"])
        self.assertEqual(autosave.read_state(self.cwd, SESSION)["saved"], token)

    def test_settings_is_read_only_without_autosave_or_session_state(self):
        self.assertFalse(autosave.copilot_home().exists())
        result = checkpoint_mcp.call_tool(self.cwd, {"name": "get_settings"})
        status = json.loads(result["content"][0]["text"])
        self.assertEqual(status["repo"], str(self.repo))
        self.assertFalse(status["features"]["autosave"]["effective"])
        self.assertFalse(autosave.copilot_home().exists())
        self.assertFalse((self.repo / ".github").exists())

        autosave.configure("global", "on", self.cwd, "autoread")
        autosave.configure("repo", "off", self.cwd, "autoread")
        self.enable()
        autosave.configure_transport(self.cwd, "mcp")
        files = {
            path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()
        }
        result = checkpoint_mcp.call_tool(
            self.cwd, {"name": "get_settings", "arguments": {}}
        )
        status = json.loads(result["content"][0]["text"])
        self.assertTrue(status["features"]["autosave"]["effective"])
        self.assertEqual(status["features"]["autoread"], {
            "global": "on", "repo": "off", "effective": False, "source": "repo",
        })
        self.assertEqual(status["mcp"]["transport"], "mcp")
        self.assertEqual(files, {
            path: path.read_bytes() for path in self.home.rglob("*") if path.is_file()
        })

    def test_settings_rejects_overrides_and_reports_invalid_configuration(self):
        for arguments in ({"cwd": str(self.home)}, {"mode": "on"}, None, []):
            with self.subTest(arguments=arguments):
                with self.assertRaisesRegex(ValueError, "no arguments"):
                    checkpoint_mcp.call_tool(self.cwd, {
                        "name": "get_settings", "arguments": arguments,
                    })
        self.enable()
        (self.repo / ".github/session-info.json").write_text('{"version":1,"autosave":"on"}')
        response, _ = checkpoint_mcp.respond({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "get_settings", "arguments": {}},
        }, self.cwd, True)
        self.assertTrue(response["result"]["isError"])
        self.assertIn("Settings lookup failed", response["result"]["content"][0]["text"])

    def test_mcp_enforces_project_binding_stale_tokens_and_opt_in(self):
        self.enable()
        self.start()
        self.prompt()
        self.stop()
        token = autosave.read_state(self.cwd, SESSION)["turn"]
        params = {"name": "save_checkpoint", "arguments": {
            "session_id": SESSION, "token": token, "summary": "Progress.",
        }}
        for arguments, error in (
            (dict(params["arguments"], summary=" "), "empty"),
            (dict(params["arguments"], session_id="../other"), "UUID"),
            (dict(params["arguments"], token="invalid"), "hexadecimal"),
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaisesRegex(ValueError, error):
                    checkpoint_mcp.call_tool(
                        self.cwd, {"name": "save_checkpoint", "arguments": arguments}
                    )
        other = self.home / "other"
        other.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        autosave.configure("repo", "on", other)
        with self.assertRaisesRegex(ValueError, "Missing autosave"):
            checkpoint_mcp.call_tool(other, params)
        self.prompt("New request.", START + 2)
        with self.assertRaisesRegex(ValueError, "stale"):
            checkpoint_mcp.call_tool(self.cwd, params)
        autosave.configure("repo", "off", self.cwd)
        with self.assertRaisesRegex(ValueError, "disabled"):
            checkpoint_mcp.call_tool(self.cwd, params)

    def test_protocol_errors_and_tool_errors_are_visible(self):
        source = io.StringIO(
            'invalid json\n'
            '{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n'
            '{"jsonrpc":"2.0","id":2,"method":"initialize","params":{}}\n'
            '{"jsonrpc":"2.0","id":3,"method":"unknown"}\n'
            '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":'
            '{"name":"execute_shell"}}\n'
        )
        output = io.StringIO()
        checkpoint_mcp.serve(self.cwd, source, output)
        responses = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(responses[0]["error"]["code"], -32700)
        self.assertEqual(responses[1]["error"]["code"], -32000)
        self.assertEqual(responses[3]["error"]["code"], -32601)
        self.assertTrue(responses[4]["result"]["isError"])

    def test_lookup_is_exact_pending_session_and_does_not_refresh_stale_save(self):
        self.enable()
        self.start()
        self.prompt()
        params = {"name": "get_checkpoint_context", "arguments": {"session_id": SESSION}}
        with self.assertRaisesRegex(ValueError, "pending"):
            checkpoint_mcp.call_tool(self.cwd, params)
        self.stop()
        before = autosave.read_state(self.cwd, SESSION)
        result = checkpoint_mcp.call_tool(self.cwd, params)
        context = json.loads(result["content"][0]["text"])
        self.assertEqual(context["session_id"], SESSION)
        self.assertEqual(context["token"], before["requested"])
        self.assertEqual(autosave.read_state(self.cwd, SESSION), before)
        other_session = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        self.event("sessionStart", sessionId=other_session, source="startup")
        self.event("userPromptSubmitted", sessionId=other_session,
                   prompt="Other session", timestamp=START + 3)
        self.event("agentStop", sessionId=other_session, stop_hook_active=False)
        self.assertEqual(
            json.loads(checkpoint_mcp.call_tool(self.cwd, params)["content"][0]["text"]),
            context,
        )
        self.prompt("New request.", START + 4)
        with self.assertRaisesRegex(ValueError, "pending"):
            checkpoint_mcp.call_tool(self.cwd, params)
        self.stop()
        with self.assertRaisesRegex(ValueError, "stale"):
            checkpoint_mcp.call_tool(self.cwd, {
                "name": "save_checkpoint",
                "arguments": dict(session_id=SESSION, token=context["token"], summary="Old"),
            })

    def test_lookup_rejects_unknown_session_extra_fields_and_disabled_autosave(self):
        self.enable()
        self.start()
        self.prompt()
        self.stop()
        for arguments, error in (
            ({"session_id": "../other"}, "UUID"),
            ({"session_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"}, "Missing"),
            ({"session_id": SESSION, "cwd": str(self.repo)}, "only"),
        ):
            with self.assertRaisesRegex(ValueError, error):
                checkpoint_mcp.call_tool(self.cwd, {
                    "name": "get_checkpoint_context", "arguments": arguments,
                })
        autosave.configure("repo", "off", self.cwd)
        with self.assertRaisesRegex(ValueError, "disabled"):
            checkpoint_mcp.call_tool(self.cwd, {
                "name": "get_checkpoint_context", "arguments": {"session_id": SESSION},
            })


if __name__ == "__main__":
    unittest.main()
