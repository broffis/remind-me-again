"""One-use project proofs for launcher-bound MCP calls."""

import hashlib
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

from storage import require_project


SERVER = "remind-me-again"
PROOF_KEY = "com.remind-me-again/proof"


def _directory(path):
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Invalid launcher proof directory.")
    return path.resolve(strict=True)


def _identity(session_id, call_id, name, arguments):
    if not isinstance(session_id, str) or str(UUID(session_id)) != session_id.lower():
        raise ValueError("Invalid launcher proof session ID.")
    if not isinstance(call_id, str) or not call_id or len(call_id) > 4096:
        raise ValueError("Invalid launcher proof tool call ID.")
    if not isinstance(name, str) or not name:
        raise ValueError("Invalid launcher proof tool name.")
    if not isinstance(arguments, dict):
        raise ValueError("Invalid launcher proof arguments.")
    content = json.dumps(
        [session_id.lower(), call_id, name, arguments],
        sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False,
    )
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _path(directory, nonce):
    if not isinstance(nonce, str) or len(nonce) != 32 or any(
        character not in "0123456789abcdef" for character in nonce
    ):
        raise ValueError("Invalid launcher proof nonce.")
    return _directory(directory) / nonce


def issue(directory, expected_project, payload):
    require_project(payload["cwd"], expected_project)
    if payload["serverName"] != SERVER:
        raise ValueError("Invalid launcher proof server.")
    session_id, call_id = payload["sessionId"], payload["toolCallId"]
    proof = _identity(session_id, call_id, payload["toolName"], payload["arguments"])
    nonce = uuid4().hex
    path = _path(directory, nonce)
    try:
        with path.open("x", encoding="ascii") as output:
            output.write(proof)
    except FileExistsError as error:
        raise ValueError("A launcher proof already exists for this call.") from error
    return nonce


def consume(directory, session_id, params):
    if not isinstance(params, dict) or not isinstance(params.get("_meta"), dict):
        raise ValueError("Missing launcher proof metadata.")
    call_id = params["_meta"].get("com.github.copilot/toolCallId")
    nonce = params["_meta"].get(PROOF_KEY)
    name = params.get("name")
    if not isinstance(name, str):
        raise ValueError("Invalid launcher proof tool name.")
    proof = _identity(session_id, call_id, name, params.get("arguments", {}))
    path = _path(directory, nonce)
    claim = path.with_name(path.name + "." + uuid4().hex)
    try:
        os.rename(path, claim)
    except FileNotFoundError as error:
        raise ValueError("Missing or already consumed launcher proof.") from error
    try:
        if claim.is_symlink() or claim.read_text(encoding="ascii") != proof:
            raise ValueError("Launcher proof does not match this call.")
    finally:
        claim.unlink()
