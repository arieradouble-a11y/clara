"""Tests for the zero-dependency Clara stdio MCP server (`clara.mcp_server`)."""
from __future__ import annotations

import io
import json

from clara.mcp_server import TOOLS, handle_message, serve_stdio


def test_mcp_initialize_ping_and_tools_list():
    init = handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None
    assert init["result"]["serverInfo"]["name"] == "clara"
    assert "tools" in init["result"]["capabilities"]

    # Notifications must return None.
    assert handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    ping = handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping == {"jsonrpc": "2.0", "id": 2, "result": {}}

    listed = handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert listed is not None
    names = {t["name"] for t in listed["result"]["tools"]}
    assert names == {t["name"] for t in TOOLS}
    assert {"clara_guard", "clara_redact", "clara_action_plan", "clara_to_document"} == names


def test_mcp_tool_calls_over_stdio():
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "clara_guard",
                "arguments": {"source": "Give 5 mg.", "output": "Give 5 ml.", "lang": "en"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "clara_redact",
                "arguments": {"text": "Email user@example.org, ИНН 7707083893"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "clara_action_plan",
                "arguments": {"text": "Заявитель обязан оплатить 500 рублей до 30.09.2026.", "lang": "ru"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {
                "name": "clara_to_document",
                "arguments": {"text": "# Пособие\n\nТекст.\n\n## Сроки\n\nДо 30 июня.", "toc_label": "Содержание"},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 14,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        },
    ]

    inp = io.StringIO("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n")
    out = io.StringIO()
    assert serve_stdio(inp, out) == 0

    responses = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    assert [r["id"] for r in responses] == [10, 11, 12, 13, 14]

    guard_res = json.loads(responses[0]["result"]["content"][0]["text"])
    assert responses[0]["result"]["isError"] is False
    assert guard_res["verdict"] == "fail" and guard_res["findings"][0]["code"] == "unit_mismatch"

    redact_res = json.loads(responses[1]["result"]["content"][0]["text"])
    assert "[EMAIL_1]" in redact_res["text"] and "[INN_1]" in redact_res["text"]
    assert "vault" not in redact_res

    plan_res = json.loads(responses[2]["result"]["content"][0]["text"])
    assert len(plan_res["items"]) == 1 and plan_res["items"][0]["action"] == "pay"

    doc_res = json.loads(responses[3]["result"]["content"][0]["text"])
    assert 'aria-label="Содержание"' in doc_res["html"] and len(doc_res["outline"]) == 2

    assert responses[4]["result"]["isError"] is True
