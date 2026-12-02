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

    def test_identical_turns_in_different_projects_reject_cross_project_token(self):
        other = self.home / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        for cwd in (self.cwd, other):
            autosave.configure("repo", "on", cwd)
            payload = {"sessionId": SESSION, "cwd": str(cwd), "timestamp": START}
            autosave.handle("sessionStart", dict(payload, source="startup"))
            autosave.handle("userPromptSubmitted", dict(payload, prompt="Same turn."))
            autosave.handle("agentStop", dict(payload, stop_hook_active=False))

        first_token = autosave.read_state(self.cwd, SESSION)["turn"]
        second_token = autosave.read_state(other, SESSION)["turn"]
        arguments = {
            "session_id": SESSION, "token": first_token, "summary": "First project.",
        }
        with self.assertRaisesRegex(ValueError, "stale"):
            checkpoint_mcp.call_tool(
                other, {"name": "save_checkpoint", "arguments": arguments}
            )
        self.assertIsNone(autosave.read_state(other, SESSION)["saved"])
        arguments.update(token=second_token, summary="Second project.")
        result = checkpoint_mcp.call_tool(
            other, {"name": "save_checkpoint", "arguments": arguments}
        )
        content = Path(result["content"][0]["text"]).read_text()
        self.assertIn("Second project.", content)
        self.assertNotIn("First project.", content)

    def test_duplicate_turn_from_repository_subdirectory_keeps_token(self):
        self.enable()
        self.start()
        self.prompt()
        token = autosave.read_state(self.cwd, SESSION)["turn"]
        self.event("userPromptSubmitted", cwd=str(self.repo),
                   prompt="Implement the change.", timestamp=START + 1)
        self.assertEqual(autosave.read_state(self.cwd, SESSION)["turn"], token)

    def test_launcher_writer_rejects_a_different_project_before_initialization(self):
        other = self.home / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        initialize = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        }) + "\n"
        command = [
            sys.executable, "-B", str(Path(checkpoint_mcp.__file__)),
            "--cwd", str(other), "--expected-project", str(self.repo),
        ]
        result = subprocess.run(
            command, input=initialize, text=True, capture_output=True,
            env=dict(os.environ, HOME=str(self.home)),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("project", result.stderr.lower())
        self.assertFalse((other / ".remind-me-again").exists())

        command[command.index(str(other))] = str(self.cwd)
        result = subprocess.run(
            command, input=initialize, text=True, capture_output=True,
            env=dict(os.environ, HOME=str(self.home)),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["id"], 1)

    def test_launcher_proof_is_bound_to_call_and_consumed_once(self):
        import launcher_guard

        proof_dir = self.home / "proofs"
        proof_dir.mkdir()
        payload = {
            "cwd": str(self.cwd), "sessionId": SESSION, "toolCallId": "call-1",
            "serverName": "remind-me-again", "toolName": "get_checkpoint_context",
            "arguments": {"session_id": SESSION}, "_meta": {},
        }
        params = {
            "name": "get_checkpoint_context",
            "arguments": {"session_id": SESSION},
            "_meta": {"com.github.copilot/toolCallId": "call-1"},
        }
        nonce = launcher_guard.issue(proof_dir, self.repo, payload)
        params["_meta"]["com.remind-me-again/proof"] = nonce
        with self.assertRaisesRegex(ValueError, "proof"):
            launcher_guard.consume(
                proof_dir, SESSION,
                dict(params, arguments={"session_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"}),
            )
        with self.assertRaisesRegex(ValueError, "proof"):
            launcher_guard.consume(proof_dir, SESSION, params)
        params["_meta"]["com.remind-me-again/proof"] = launcher_guard.issue(
            proof_dir, self.repo, payload
        )
        launcher_guard.consume(proof_dir, SESSION, params)
        with self.assertRaisesRegex(ValueError, "proof"):
            launcher_guard.consume(proof_dir, SESSION, params)

    def test_launcher_writer_requires_one_proof_for_each_tool_call(self):
        import launcher_guard

        proof_dir = self.home / "proofs"
        proof_dir.mkdir()
        nonce = launcher_guard.issue(proof_dir, self.repo, {
            "cwd": str(self.cwd), "sessionId": SESSION, "toolCallId": "call-1",
            "serverName": "remind-me-again", "toolName": "get_settings",
            "arguments": {}, "_meta": {},
        })
        call = {
            "name": "get_settings", "arguments": {},
            "_meta": {"com.github.copilot/toolCallId": "call-1",
                      "com.remind-me-again/proof": nonce},
        }
        messages = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"id": 2, "method": "tools/call", "params": call},
            {"id": 3, "method": "tools/call", "params": call},
            {"id": 4, "method": "tools/call", "params": {"name": "get_settings"}},
        ]
        result = subprocess.run(
            [sys.executable, "-B", str(Path(checkpoint_mcp.__file__)),
             "--cwd", str(self.cwd), "--expected-project", str(self.repo),
             "--proof-directory", str(proof_dir)],
            input="".join(json.dumps(dict(message, jsonrpc="2.0")) + "\n"
                          for message in messages),
            env=dict(os.environ, HOME=str(self.home), COPILOT_AGENT_SESSION_ID=SESSION),
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertIn("content", responses[1]["result"])
        self.assertTrue(responses[2]["result"]["isError"])
        self.assertTrue(responses[3]["result"]["isError"])
        self.assertIn("proof", responses[2]["result"]["content"][0]["text"].lower())

    def test_denied_call_cannot_reuse_proof_after_project_change(self):
        import launcher_guard

        other = self.home / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        proofs = self.home / "proofs"
        proofs.mkdir()
        payload = {
            "cwd": str(self.cwd), "sessionId": SESSION, "toolCallId": "reused-id",
            "serverName": "remind-me-again", "toolName": "get_settings",
            "arguments": {}, "_meta": {},
        }
        nonce = launcher_guard.issue(proofs, self.repo, payload)
        with self.assertRaisesRegex(ValueError, "project"):
            launcher_guard.issue(proofs, self.repo, dict(payload, cwd=str(other)))
        with self.assertRaisesRegex(ValueError, "proof"):
            launcher_guard.consume(proofs, SESSION, {
                "name": "get_settings", "arguments": {},
                "_meta": {"com.github.copilot/toolCallId": "reused-id"},
            })
        self.assertIsNotNone(nonce)

    def test_launcher_proof_rejects_mismatched_call_identity(self):
        import launcher_guard

        proof_dir = self.home / "proofs"
        proof_dir.mkdir()
        payload = {
            "cwd": str(self.cwd), "sessionId": SESSION, "toolCallId": "call-1",
            "serverName": "remind-me-again", "toolName": "get_settings",
            "arguments": {}, "_meta": {},
        }
        cases = [
            ("aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa", "call-1", "get_settings"),
            (SESSION, "call-2", "get_settings"),
            (SESSION, "call-1", "save_checkpoint"),
        ]
        for session_id, call_id, name in cases:
            with self.subTest(session_id=session_id, call_id=call_id, name=name):
                nonce = launcher_guard.issue(proof_dir, self.repo, payload)
                params = {
                    "name": name, "arguments": {},
                    "_meta": {"com.github.copilot/toolCallId": call_id,
                              "com.remind-me-again/proof": nonce},
                }
                with self.assertRaisesRegex(ValueError, "proof"):
                    launcher_guard.consume(proof_dir, session_id, params)
                self.assertEqual(list(proof_dir.iterdir()), [])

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
