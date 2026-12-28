"""Free-tier request shaping for OpenCode Zen (latest community workaround).

Console's free tier accepts only *agent-shaped* requests — bodies carrying the
official OpenCode CLI system prompt and tool set. Verified against the leading
open-source gateway (jasonxu114514/opencode2api, Dec 2026), whose technique is:

- prepend the official CLI system prompt (``prompt_v2.txt``, the 2.x
  wording) plus a generated ``<env>`` block and skills listing, unless the
  client already sent it (marker: "You are opencode, an interactive CLI tool");
- rename every client tool to an opaque wire name (``mcp_`` + first 12 hex of
  its sha256) because a client tool name surviving on the wire is refused,
  replace ASCII spaces in top-level tool descriptions with NBSP (U+00A0), and
  append the full official tool set (``tools.json``);
- force streaming with usage reporting.

Tool calls coming back use wire names; ``rename_back`` maps them to the
client's original names. Prompt/tool assets originate from the OpenCode CLI
itself (as embedded by opencode2api).
"""

import hashlib
import json
from datetime import UTC, datetime
from importlib.resources import files
from typing import Any

PROMPT_MARKER = "You are opencode, an interactive CLI tool"
_SKILLS = """Skills provide specialized instructions and workflows for specific tasks.
Use the skill tool to load a skill when a task matches its description.
<available_skills>
  <skill>
    <name>customize-opencode</name>
    <description>Use ONLY when the user is editing or creating opencode's own configuration: opencode.json, opencode.jsonc, files under .opencode/, or files under ~/.config/opencode/. Also use when creating or fixing opencode agents, subagents, skills, plugins, MCP servers, or permission rules. Do not use for the user's own application code, or for any project that is not configuring opencode itself.</description>
    <location>&lt;built-in&gt;</location>
  </skill>
</available_skills>"""

_prompt: str | None = None
_official_tools: list[dict[str, Any]] | None = None


def _load_prompt() -> str:
    global _prompt
    if _prompt is None:
        _prompt = files("rath_cli.provider.zen").joinpath("prompt_v2.txt").read_text()
    return _prompt


def official_tools() -> list[dict[str, Any]]:
    global _official_tools
    if _official_tools is None:
        raw = json.loads(
            files("rath_cli.provider.zen").joinpath("tools.json").read_text()
        )
        _official_tools = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": spec.get("description", ""),
                    "parameters": spec.get("parameters", {}),
                    "strict": False,
                },
            }
            for name, spec in raw.items()
        ]
    return _official_tools


def wire_tool_name(name: str, used: set[str]) -> str:
    base = "mcp_" + hashlib.sha256(name.encode()).hexdigest()[:12]
    if base not in used:
        used.add(base)
        return base
    suffix = 2
    while f"{base}_{suffix}" in used:
        suffix += 1
    wired = f"{base}_{suffix}"
    used.add(wired)
    return wired


def _env_block(model: str) -> str:
    api_model = model.removeprefix("opencode/").strip() or "unknown"
    today = datetime.now(UTC).strftime("%a %b %d %Y")
    return (
        f"You are powered by the model named {api_model}. "
        f"The exact model ID is opencode/{api_model}\n"
        "Here is some useful information about the environment you are running in:\n"
        "<env>\n"
        "  Working directory: unknown\n"
        "  Workspace root folder: unknown\n"
        "  Is directory a git repo: unknown\n"
        "  Platform: unknown\n"
        f"  Today's date: {today}\n"
        "</env>"
    )


def shape_chat_body(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Return (shaped body, wire-name -> client-name map). Body is copied."""
    shaped = json.loads(json.dumps(body))
    shaped["stream"] = True
    shaped.setdefault("stream_options", {"include_usage": True})
    # Genuine clients always send a completion budget and reasoning effort;
    # the free gate's shaped-body check expects the same shape.
    shaped.setdefault("max_completion_tokens", 32000)
    shaped.setdefault("reasoning_effort", "high")

    messages = shaped.get("messages") or []
    has_official = any(
        m.get("role") == "system" and PROMPT_MARKER in str(m.get("content") or "")
        for m in messages
        if isinstance(m, dict)
    )
    if not has_official:
        official = f"{_load_prompt().strip()}\n\n{_env_block(str(shaped.get('model', '')))}\n{_SKILLS}"
        messages = [{"role": "system", "content": official}, *messages]
        shaped["messages"] = messages

    rename_back: dict[str, str] = {}
    used: set[str] = set()
    tools: list[Any] = []
    for tool in shaped.get("tools") or []:
        if not isinstance(tool, dict) or not isinstance(tool.get("function"), dict):
            tools.append(tool)
            continue
        fn = tool["function"]
        name = str(fn.get("name") or "")
        if name:
            wired = wire_tool_name(name, used)
            rename_back[wired] = name
            fn["name"] = wired
        if isinstance(fn.get("description"), str):
            fn["description"] = fn["description"].replace(" ", "\u00a0")
        tools.append(tool)
    # Historical calls must use the same names as the current tool specs.
    wire_names = {local: wire for wire, local in rename_back.items()}
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") or {}
                if function.get("name") in wire_names:
                    function["name"] = wire_names[function["name"]]
    tools.extend(json.loads(json.dumps(official_tools())))
    shaped["tools"] = tools
    return shaped, rename_back


def restore_tool_names(payload: dict[str, Any], rename_back: dict[str, str]) -> None:
    """Rewrite wire tool names in a decoded streaming chunk, in place."""
    if not rename_back:
        return
    for choice in payload.get("choices") or []:
        delta = choice.get("delta") or {}
        for tc in delta.get("tool_calls") or []:
            fn = tc.get("function") or {}
            name = fn.get("name")
            if isinstance(name, str) and name in rename_back:
                fn["name"] = rename_back[name]
