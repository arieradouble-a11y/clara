"""Zero-dependency Model Context Protocol (MCP) server for Clara over stdio.

Exposes Clara's offline, deterministic tools to any MCP-compatible AI client
(Claude Desktop, Cursor, Windsurf, VS Code, Antigravity):

  - `clara_guard`:       verify a rewrite/summary for dropped/altered facts & units
  - `clara_redact`:      locally redact PII & financial requisites into placeholders
  - `clara_action_plan`: extract source-linked action cards (RU/EN)
  - `clara_to_document`: reshape Markdown into a static navigable HTML document

Run via:
    clara mcp
    python -m clara.mcp_server
"""
from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__
from .actions import action_plan
from .docview import to_document
from .guardrail import guard
from .pii import redact
from .structure import block_dict

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "clara_guard",
        "description": (
            "Deterministically verify a plain-language rewrite or summary against a source text "
            "(offline, ~0.3ms). Detects dropped/invented numbers, dates, identifiers, dosage/deadline "
            "unit swaps (mg vs ml, business vs calendar days), lost negations, and swapped actor-fact relations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Original source text."},
                "output": {"type": "string", "description": "Rewritten or summarized text to verify."},
                "lang": {"type": "string", "default": "en", "description": "Language pack: en, ru, es, de, fr."},
                "strict": {
                    "type": "boolean",
                    "default": False,
                    "description": "Escalate lost negations and relation changes to fail/block.",
                },
            },
            "required": ["source", "output"],
        },
    },
    {
        "name": "clara_redact",
        "description": (
            "Locally redact PII and financial requisites (email, phone, IBAN, Luhn-checked cards, "
            "Russian INN/KPP/BIK/OGRN/SNILS/passport/20-digit account, US SSN) into stable "
            "placeholders like [PHONE_1] and [INN_1]. Vault values are omitted unless requested."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to redact locally."},
                "include_vault": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include placeholder-to-original vault mapping in output.",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "clara_action_plan",
        "description": (
            "Extract source-linked action cards (actor, action, amount, deadline, condition, "
            "documents to submit, and exact Unicode source offsets) offline for RU/EN notices."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Notice or instruction text (RU or EN)."},
                "lang": {"type": "string", "enum": ["en", "ru"], "default": "en"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "clara_to_document",
        "description": (
            "Reshape Markdown into a static, heading-navigable, accessible HTML <article> with "
            "generated table of contents, focusable headings, and labelled code blocks. Changes zero words."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Markdown text."},
                "title": {"type": "string", "description": "Optional document H1 title."},
                "toc_label": {"type": "string", "default": "Contents"},
                "code_label": {"type": "string", "default": "Code"},
            },
            "required": ["text"],
        },
    },
]


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> tuple[dict[str, Any], bool]:
    """Execute one Clara MCP tool. Returns (payload_dict, is_error)."""
    args = arguments or {}
    try:
        if name == "clara_guard":
            res = guard(
                str(args["source"]),
                str(args["output"]),
                lang=str(args.get("lang", "en")),
                strict=bool(args.get("strict", False)),
            )
            return res.to_dict(), False
        if name == "clara_redact":
            red = redact(str(args["text"]))
            return red.to_dict(include_vault=bool(args.get("include_vault", False))), False
        if name == "clara_action_plan":
            return action_plan(str(args["text"]), str(args.get("lang", "en"))), False
        if name == "clara_to_document":
            doc = to_document(
                str(args["text"]),
                title=args.get("title"),
                toc_label=str(args.get("toc_label", "Contents")),
                code_label=str(args.get("code_label", "Code")),
            )
            return {
                "html": doc["html"],
                "outline": doc["outline"],
                "blocks": [block_dict(b) for b in doc["blocks"]],
            }, False
        return {"error": f"Unknown tool: {name}"}, True
    except (KeyError, TypeError, ValueError) as e:
        return {"error": str(e)}, True


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 MCP message. Returns a response dict or None for notifications."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    # Notifications have no `id` and expect no reply.
    if req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "clara", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = str(params.get("name", ""))
        tool_args = params.get("arguments")
        if tool_args is not None and not isinstance(tool_args, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "'arguments' must be a JSON object"},
            }
        payload, is_err = call_tool(tool_name, tool_args)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "isError": is_err,
            },
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Run the newline-delimited JSON-RPC stdio loop until EOF."""
    inp = stdin or sys.stdin
    out = stdout or sys.stdout
    for raw_line in inp:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict):
                raise ValueError("Request must be a JSON object")
        except Exception as e:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {e}"},
            }
            out.write(json.dumps(err, ensure_ascii=False) + "\n")
            out.flush()
            continue

        resp = handle_message(msg)
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
