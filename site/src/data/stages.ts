export const REPO_URL = "https://github.com/UltraInstinct21/harness";

export type FileChangeKind = "added" | "modified" | "unchanged";

export interface ChapterFile {
  path: string;
  language: "python" | "toml" | "text";
  change: FileChangeKind;
  summary: string;
  code: string;
}

export interface BuildChapter {
  id: string;
  chapterNumber: string;
  title: string;
  tagline: string;
  testCount: number;
  goal: string;
  summary: string;
  whatWasBuilt: string[];
  keyLearnings: { title: string; detail: string }[];
  limitationsAtStage: string[];
  bridgeToNext: string;
  relatedDeepDive: { id: string; label: string };
  files: ChapterFile[];
}

export const BUILD_CHAPTERS: BuildChapter[] = [
  {
    id: "chapter-0-first-stream",
    chapterNumber: "Part 0",
    title: "Project setup and first token stream",
    tagline:
      "Start from bare Python 3.14 and stream live tokens directly over HTTP without any SDK.",
    testCount: 0,
    goal: "Establish a minimal Python 3.14 package with uv and prove token-by-token streaming directly against an OpenAI-compatible HTTP endpoint.",
    summary:
      "Every agent harness begins with one fundamental loop: sending messages over HTTP and reading tokens back before the full response finishes. Part 0 sets up the Python 3.14 package with uv and opens a raw streaming POST request to OpenRouter in client.py, printing tokens straight to stdout without any provider SDK.",
    whatWasBuilt: [
      "Initialized a src/harness package managed by uv with the uv_build backend, pinned to Python 3.14, with httpx, pydantic (installed upfront for future schemas), python-dotenv, pytest, and ruff.",
      "Wrote src/harness/client.py to POST a single prompt to OpenRouter /api/v1/chat/completions with stream=True and parse SSE lines inline via response.aiter_lines().",
      "Excluded .env files in .gitignore so API credentials never enter source control.",
    ],
    keyLearnings: [
      {
        title: "OpenAI-compatible SSE is just HTTP text lines",
        detail:
          "Without any provider SDK, a single httpx.AsyncClient.stream('POST', ...) call plus checking for 'data: ' prefixes and the '[DONE]' sentinel is enough to render live tokens.",
      },
      {
        title: "Incremental terminal output needs explicit flushing",
        detail:
          "Printing each streamed delta with print(content, end='', flush=True) bypasses Python's default line buffering so tokens appear immediately as chunks arrive over the wire.",
      },
    ],
    limitationsAtStage: [
      "Single hardcoded user prompt; no interactive loop or multi-turn memory.",
      "Zero error handling: missing env vars, network dropouts, HTTP 4xx/5xx errors, or malformed JSON all crash immediately.",
      "Naive SSE framing via aiter_lines() assumes every data line starts with 'data: ' (with a space) and ignores multi-line data events, keep-alive comments, and split CRLF framing.",
      "Zero automated tests.",
    ],
    bridgeToNext:
      "A one-shot prompt proves the wire connection works, but real agents converse across turns and survive flaky networks. Part 1 turns this script into an interactive multi-turn loop with atomic failure rollback.",
    relatedDeepDive: {
      id: "four-granularities",
      label: "The four granularities of LLM streaming",
    },
    files: [
      {
        path: "src/harness/client.py",
        language: "python",
        change: "added",
        summary: "First raw OpenRouter streaming completion script with inline SSE parsing.",
        code: `import asyncio
import json
import os

import httpx
from dotenv import load_dotenv

load_dotenv()


async def main():
    async with httpx.AsyncClient() as client:
        async with client.stream(
            "POST",
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"
            },
            json={
                "model": os.environ["MODEL_ID"],
                "stream": True,
                "messages": [
                    {
                        "role": "user",
                        "content": "Explain Python generators.",
                    }
                ],
            },
            timeout=60.0,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data == "[DONE]":
                    break
                content = json.loads(data)["choices"][0]["delta"].get("content")
                if content:
                    print(content, end="", flush=True)


if __name__ == "__main__":
    asyncio.run(main())`,
      },
      {
        path: "pyproject.toml",
        language: "toml",
        change: "added",
        summary: "Package metadata, Python 3.14 target, runtime and dev dependencies.",
        code: `[project]
name = "harness"
version = "0.1.0"
description = "Add your description here"
readme = "README.md"
authors = [
    { name = "UltraInstinct21", email = "sarthirajorekar2005@gmail.com" }
]
requires-python = ">=3.14"
dependencies = [
    "dotenv>=0.9.9",
    "httpx>=0.29.0",
    "pydantic>=2.14.4",
]

[project.scripts]
harness = "harness:main"

[build-system]
requires = ["uv_build>=0.13.7,<0.14.0"]
build-backend = "uv_build"

[dependency-groups]
dev = [
    "pytest>=9.2.0",
    "ruff>=0.17.6",
]`,
      },
    ],
  },
  {
    id: "chapter-1-multi-turn-loop",
    chapterNumber: "Part 1",
    title: "Multi-turn chat loop and atomic error recovery",
    tagline:
      "Preserve conversation context across turns and keep history consistent when network calls fail.",
    testCount: 0,
    goal: "Turn the single-shot script into a resilient interactive REPL that preserves multi-turn conversation history and rolls back cleanly on failures.",
    summary:
      "With streaming proven, client.py grows into an interactive terminal conversation loop. Every turn sends the accumulated messages list, buffers streamed tokens into chunks, and pairs Python's try/except/else structure with messages.pop() so a failed request never leaves an orphaned user prompt behind.",
    whatWasBuilt: [
      "Added upfront environment validation for OPENROUTER_API_KEY and MODEL_ID with a clean early exit on KeyError instead of a mid-request traceback.",
      "Replaced the hardcoded prompt with a while True REPL supporting 'exit', Ctrl+C (KeyboardInterrupt), and Ctrl+D (EOFError).",
      "Tracked conversation history in messages and sent the full array on every POST request, adding an explicit Content-Type: application/json header.",
      "Accumulated streamed tokens in chunks and appended the assistant reply in the try/except/else block so history only advances on full completion.",
      "Added separate exception handlers for httpx.TimeoutException, httpx.HTTPStatusError, and httpx.RequestError, rolling back failed user prompts via messages.pop().",
      "Wrapped SSE JSON decoding in try/except (json.JSONDecodeError, KeyError, IndexError) to skip malformed or non-content frames.",
    ],
    keyLearnings: [
      {
        title: "Atomic turn state with try / except / else",
        detail:
          "Because the assistant message is appended inside else and every except branch pops the pending user message, alternating user/assistant turn invariants survive timeouts and transport errors.",
      },
      {
        title: "Streaming error responses require buffering the body",
        detail:
          "Inside httpx streaming responses, the response body is not buffered by default. This stage introduced await e.response.aread() before accessing e.response.text, which later exposed a subtle httpx stream-closing trap dissected in Deep Dive 4.",
      },
    ],
    limitationsAtStage: [
      "Opens a brand-new httpx.AsyncClient() on every turn, discarding TCP/TLS keep-alive connection pooling.",
      "Checks prompt.lower() == 'exit' after appending to messages (harmless because the loop breaks immediately, but slightly out of order).",
      "Mixes CLI I/O (input, print, os.environ) with HTTP streaming and JSON parsing in a single 76-line function, making unit testing impossible.",
      "Silently ignores malformed JSON instead of distinguishing real protocol failures from metadata chunks.",
    ],
    bridgeToNext:
      "When everything lives inside one async main() function, you cannot test a single edge case without hitting a live API. Part 2 creates the first architectural seam by pulling pure parsing out into a standalone function.",
    relatedDeepDive: {
      id: "errors-and-real-bugs",
      label: "Error taxonomy, atomic state, and real bugs",
    },
    files: [
      {
        path: "src/harness/client.py",
        language: "python",
        change: "modified",
        summary: "Interactive multi-turn REPL with env validation, chunk accumulation, and rollback.",
        code: `import httpx 
import os 
import asyncio
import json
from dotenv import load_dotenv

load_dotenv()
    
async def main():
    try: 
        api_key = os.environ["OPENROUTER_API_KEY"]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(f"Environment variable {e} not found. Please set it in your .env file.")
        return
    messages = []
    while True:
        try:
            prompt = input("\\nEnter your prompt (or 'exit' to quit): ")
        except (KeyboardInterrupt, EOFError):
            print("\\nExiting.")
            break
        messages.append({"role": "user", "content": prompt})
        chunks = []
        if prompt.lower() == "exit":
            break
        try:
            async with httpx.AsyncClient() as client:
                async with client.stream(
                    "POST",
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": model_id,
                        "stream": True,
                        "messages": [
                            {"role": msg["role"], "content": msg["content"]} for msg in messages
                        ]
                    },
                    timeout=60.0,
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data = line[6:]
                        if data == "[DONE]":
                            break
                        try:
                            payload = json.loads(data)
                            delta = payload["choices"][0]["delta"].get("content")
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue  # skip malformed or non-content chunks

                        if delta:
                            chunks.append(delta)
                            print(delta, end="", flush=True)
        
        except httpx.TimeoutException:
            print("\\nRequest timed out. Try again.")
            messages.pop()  # undo the failed user message
        except httpx.HTTPStatusError as e:
            await e.response.aread()
            print(f"\\nAPI error {e.response.status_code}: {e.response.text}")
            messages.pop()
        except httpx.RequestError as e:
            print(f"\\nNetwork error: {e}")
            messages.pop()
        else:
            # Runs ONLY if no exception occurred in the try block
            messages.append({"role": "assistant", "content": "".join(chunks)})
if __name__ == "__main__":
    asyncio.run(main())`,
      },
    ],
  },
  {
    id: "chapter-2-pure-parser-tests",
    chapterNumber: "Part 2",
    title: "Isolating pure parsing logic and first unit tests",
    tagline:
      "Separate pure string-to-delta decoding from network I/O to unlock instant pytest feedback.",
    testCount: 5,
    goal: "Pull pure parsing logic out of the async I/O loop so SSE line handling can be verified instantaneously with pytest.",
    summary:
      "The first clean seam in the codebase: extracting parse_sse_line(line: str) -> str | None separates string decoding from httpx networking and enables the project's first 5 unit tests. Just as importantly, writing those tests reveals a subtle semantic flaw in collapsing all non-content events to None.",
    whatWasBuilt: [
      "Extracted parse_sse_line(line: str) -> str | None as a pure, side-effect-free function at the top of src/harness/client.py.",
      "Created tests/test_client.py with 5 deterministic unit tests covering valid deltas, [DONE], keepalive comments, blank lines, malformed JSON, and usage-only payloads without choices.",
    ],
    keyLearnings: [
      {
        title: "Testability starts by isolating pure functions",
        detail:
          "Before mocking HTTP transports, moving pure data transformation out of the network loop makes edge cases trivial to test in milliseconds.",
      },
      {
        title: "Collapsing control signals to None hides protocol failures",
        detail:
          "Returning None for [DONE], keepalive comments, usage chunks, AND malformed JSON subtly dropped the early break on [DONE] and made a truncated TCP stream indistinguishable from a completed response.",
      },
    ],
    limitationsAtStage: [
      "Returning None conflates four distinct events: [DONE] termination, keep-alive comments, usage-only metadata, and malformed JSON.",
      "The REPL and HTTP client are still fused together in client.py.",
      "Unused imports (pytest, httpx, asyncio) were left in tests/test_client.py until the next refactor.",
    ],
    bridgeToNext:
      "With parsing isolated, the remaining coupling is obvious: terminal I/O and HTTP lifecycle are still tangled together. Part 3 separates the reusable async LLMClient library from the CLI consumer.",
    relatedDeepDive: {
      id: "deterministic-testing",
      label: "Deterministic async testing without live APIs",
    },
    files: [
      {
        path: "src/harness/client.py",
        language: "python",
        change: "modified",
        summary: "Extracts pure parse_sse_line() out of the streaming loop.",
        code: `import httpx 
import os 
import asyncio
import json
from dotenv import load_dotenv


def parse_sse_line(line: str) -> str | None:
    if not line.startswith("data: "):
        return None
    data = line[6:]
    if data == "[DONE]":
        return None
    try:
        payload = json.loads(data)
        return payload["choices"][0]["delta"].get("content")
    except (json.JSONDecodeError, KeyError, IndexError):
        return None

load_dotenv()
    
async def main():
    try: 
        api_key = os.environ["OPENROUTER_API_KEY"]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(f"Environment variable {e} not found. Please set it in your .env file.")
        return
    messages = []
    while True:
        try:
            prompt = input("\\nEnter your prompt (or 'exit' to quit): ")
        except (KeyboardInterrupt, EOFError):
            print("\\nExiting.")
            break
        messages.append({"role": "user", "content": prompt})
        chunks = []
        if prompt.lower() == "exit":
            break
        try:
            async with httpx.AsyncClient() as client:
                async with client.stream(
                    "POST",
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": model_id,
                        "stream": True,
                        "messages": [
                            {"role": msg["role"], "content": msg["content"]} for msg in messages
                        ]
                    },
                    timeout=60.0,
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        parse_result = parse_sse_line(line)

                        if parse_result:
                            chunks.append(parse_result)
                            print(parse_result, end="", flush=True)
        
        except httpx.TimeoutException:
            print("\\nRequest timed out. Try again.")
            messages.pop()  # undo the failed user message
        except httpx.HTTPStatusError as e:
            await e.response.aread()
            print(f"\\nAPI error {e.response.status_code}: {e.response.text}")
            messages.pop()
        except httpx.RequestError as e:
            print(f"\\nNetwork error: {e}")
            messages.pop()
        else:
            # Runs ONLY if no exception occurred in the try block
            messages.append({"role": "assistant", "content": "".join(chunks)})
if __name__ == "__main__":
    asyncio.run(main())`,
      },
      {
        path: "tests/test_client.py",
        language: "python",
        change: "added",
        summary: "First 5 unit tests covering parse_sse_line behavior.",
        code: `import pytest
import httpx
import asyncio
from harness.client import parse_sse_line



def test_parse_valid_content_chunk():
    # Arrange
    line = 'data: {"choices": [{"delta": {"content": "Hello"}}]}'

    # Act
    result = parse_sse_line(line)

    # Assert
    assert result == "Hello"


def test_parse_ignores_done_marker():
    assert parse_sse_line("data: [DONE]") is None


def test_parse_ignores_non_data_lines():
    assert parse_sse_line(": openrouter keepalive") is None
    assert parse_sse_line("") is None


def test_parse_handles_malformed_json():
    assert parse_sse_line("data: {not valid json") is None


def test_parse_handles_missing_choices():
    assert parse_sse_line('data: {"usage": {"tokens": 10}}') is None`,
      },
    ],
  },
  {
    id: "chapter-3-library-vs-cli",
    chapterNumber: "Part 3",
    title: "Decoupling LLMClient from the interactive CLI",
    tagline:
      "Turn a terminal script into a library with persistent connection pooling and injectable transports.",
    testCount: 5,
    goal: "Separate the reusable async HTTP client from terminal I/O, introduce connection pooling and injectable transports, and expose a real CLI entry point.",
    summary:
      "This refactor marks the shift from a script to a library. LLMClient owns a single long-lived httpx.AsyncClient with async context manager cleanup and exposes both generate() and stream(), while cli.py becomes a thin consumer handling prompts and printing.",
    whatWasBuilt: [
      "Created LLMClient in src/harness/client.py with zero CLI I/O (no print, input, load_dotenv, or os.environ).",
      "Configured a single persistent httpx.AsyncClient per LLMClient instance with base_url, auth headers, timeout, and optional transport: httpx.AsyncBaseTransport | None for dependency-injected testing.",
      "Implemented __aenter__ -> Self, __aexit__, and aclose(), plus both non-streaming generate(messages) -> str and streaming stream(messages) -> AsyncIterator[str].",
      "Extracted the interactive REPL into src/harness/cli.py, fixed the 'exit' check to run before appending to messages, and wired harness = 'harness.cli:main' in pyproject.toml.",
      "Exported LLMClient from src/harness/__init__.py, configured ruff line-length = 88, and created an empty src/harness/sse.py placeholder for Part 4.",
    ],
    keyLearnings: [
      {
        title: "Library-first boundaries pay off immediately",
        detail:
          "Once LLMClient yields strings instead of calling print(), the exact same client can drive a terminal REPL, a test suite, a web server, or an agent loop.",
      },
      {
        title: "Connection pooling via persistent AsyncClient",
        detail:
          "Moving httpx.AsyncClient into LLMClient.__init__ keeps TCP sockets and TLS sessions warm across multi-turn conversations instead of negotiating a fresh handshake every turn.",
      },
      {
        title: "Constructor dependency injection beats monkeypatching",
        detail:
          "Accepting transport: httpx.AsyncBaseTransport | None lets httpx.MockTransport plug directly into the real client stack without patching globals.",
      },
    ],
    limitationsAtStage: [
      "src/harness/sse.py is still empty; stream() continues to rely on response.aiter_lines() and single-line parse_sse_line().",
      "No contextlib.aclosing protection yet, so breaking early from async for chunk in client.stream(...) can leave the HTTP stream open until garbage collection.",
      "Does not detect truncated streams (premature EOF) or HTTP 200 mid-stream error payloads.",
    ],
    bridgeToNext:
      "With the library boundary clean and transport injection ready, Part 4 builds the real protocol foundation: a WHATWG-compliant SSE parser, deterministic cancellation cleanup, explicit mid-stream errors, and a 27-test mock-HTTP suite.",
    relatedDeepDive: {
      id: "async-generators-aclosing",
      label: "Async generators, aclosing, and cancellation mechanics",
    },
    files: [
      {
        path: "src/harness/client.py",
        language: "python",
        change: "modified",
        summary: "Reusable pooled LLMClient with async context manager, generate(), and stream().",
        code: `import json
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self

import httpx


def parse_sse_line(line: str) -> str | None:
    if not line.startswith("data: "):
        return None
    data = line[6:]
    if data == "[DONE]":
        return None
    try:
        payload = json.loads(data)
        return payload["choices"][0]["delta"].get("content")
    except (json.JSONDecodeError, KeyError, IndexError):
        return None


class LLMClient:
    def __init__(
        self,
        api_key: str,
        model_id: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float | httpx.Timeout = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model_id = model_id
        self.base_url = base_url
        self.timeout = timeout
        self.transport = transport
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout,
            transport=self.transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def generate(self, messages: list[dict[str, str]]) -> str:
        response = await self._client.post(
            "/chat/completions",
            json={
                "model": self.model_id,
                "stream": False,
                "messages": [
                    {"role": msg["role"], "content": msg["content"]}
                    for msg in messages
                ],
            },
        )
        response.raise_for_status()
        payload = response.json()
        return payload["choices"][0]["message"]["content"]

    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        async with self._client.stream(
            "POST",
            "/chat/completions",
            json={
                "model": self.model_id,
                "stream": True,
                "messages": [
                    {"role": msg["role"], "content": msg["content"]}
                    for msg in messages
                ],
            },
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                parse_result = parse_sse_line(line)
                if parse_result is not None:
                    yield parse_result`,
      },
      {
        path: "src/harness/cli.py",
        language: "python",
        change: "added",
        summary: "Interactive CLI consumer built cleanly on top of LLMClient.",
        code: `import asyncio
import os

import httpx
from dotenv import load_dotenv

from harness.client import LLMClient

    
async def _run() -> None:
    
    load_dotenv()
    try: 
        api_key = os.environ["OPENROUTER_API_KEY"]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(f"Environment variable {e} not found. Please set it in your .env file.")
        return
    messages = []
    async with LLMClient(api_key=api_key, model_id=model_id) as client:
        print(
            "Welcome to the LLM Client. Type your prompt and press Enter. "
            "Type 'exit' to quit."
        )

        while True:
            try:
                prompt = input("\\nEnter your prompt (or 'exit' to quit): ")
            except (KeyboardInterrupt, EOFError):
                print("\\nExiting.")
                break
            if prompt.lower() == "exit":
                break
            messages.append({"role": "user", "content": prompt})
            chunks: list[str] = []
            try:
                print("\\nModel response: ", end="", flush=True)
                async for chunk in client.stream(messages):
                    chunks.append(chunk)
                    print(chunk, end="", flush=True)
                print()
            except httpx.TimeoutException:
                print("\\nRequest timed out. Try again.")
                messages.pop()  # undo the failed user message
            except httpx.HTTPStatusError as e:
                await e.response.aread()
                print(f"\\nAPI error {e.response.status_code}: {e.response.text}")
                messages.pop()
            except httpx.RequestError as e:
                print(f"\\nNetwork error: {e}")
                messages.pop()
            else:
                # Runs ONLY if no exception occurred in the try block
                messages.append({"role": "assistant", "content": "".join(chunks)})
      
            
def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()`,
      },
      {
        path: "src/harness/__init__.py",
        language: "python",
        change: "modified",
        summary: "Exposes LLMClient as the package public API.",
        code: `from harness.client import LLMClient

__all__ = ["LLMClient"]`,
      },
      {
        path: "tests/test_client.py",
        language: "python",
        change: "modified",
        summary: "Cleaned unused imports from the 5 unit tests.",
        code: `from harness.client import parse_sse_line


def test_parse_valid_content_chunk():
    # Arrange
    line = 'data: {"choices": [{"delta": {"content": "Hello"}}]}'

    # Act
    result = parse_sse_line(line)

    # Assert
    assert result == "Hello"


def test_parse_ignores_done_marker():
    assert parse_sse_line("data: [DONE]") is None


def test_parse_ignores_non_data_lines():
    assert parse_sse_line(": openrouter keepalive") is None
    assert parse_sse_line("") is None


def test_parse_handles_malformed_json():
    assert parse_sse_line("data: {not valid json") is None


def test_parse_handles_missing_choices():
    assert parse_sse_line('data: {"usage": {"tokens": 10}}') is None`,
      },
    ],
  },
  {
    id: "chapter-4-sse-cancellation-tests",
    chapterNumber: "Part 4 (Current)",
    title: "WHATWG generic SSE parser, cancellation cleanup, and 27 async tests",
    tagline:
      "Complete the 3-layer streaming engine with chunk-safe framing, StreamError, aclosing(), and deterministic mock-HTTP tests.",
    testCount: 27,
    goal: "Complete the async streaming foundation with provider-agnostic WHATWG SSE wire framing, explicit protocol error semantics, deterministic generator cleanup via aclosing, and full mock-HTTP test coverage.",
    summary:
      "The current architecture crystallizes into a clean 3-layer stack (sse.py -> client.py -> cli.py). Wire framing is completely decoupled from OpenAI JSON payloads, stream truncation and HTTP-200 mid-stream errors raise StreamError, early breaks and task cancellations deterministically close HTTP responses, and 27 offline tests verify every failure path.",
    whatWasBuilt: [
      "Implemented src/harness/sse.py with frozen slotted SSEEvent, stateful chunk-boundary-safe SSEParser (handling LF, CRLF, CR including trailing '\\r' hold-back, multi-line data joining, comments, event/id/retry), and iter_sse_events().",
      "Added StreamError and parse_stream_payload(data) -> tuple[str | None, bool] in src/harness/client.py to surface malformed JSON, HTTP-200 mid-stream {'error': ...} frames, finish_reason, empty deltas, and usage-only chunks cleanly.",
      "Switched LLMClient.stream() from aiter_lines() to response.aiter_text() piped through aclosing(iter_sse_events(...)), tracking completion via [DONE] or finish_reason and raising StreamError on premature EOF.",
      "Wrapped client.stream(messages) in contextlib.aclosing(...) inside src/harness/cli.py, added StreamError handling, and handled asyncio.CancelledError by preserving partial output if any tokens arrived before re-raising.",
      "Exported StreamError alongside LLMClient in src/harness/__init__.py and added pytest-asyncio (asyncio_mode = 'auto') in pyproject.toml.",
      "Added 10 SSE framing unit tests in tests/test_sse.py and expanded tests/test_client.py to 17 tests using TrackingByteStream, asyncio.Event gates, and httpx.MockTransport.",
    ],
    keyLearnings: [
      {
        title: "Keep wire framing blind to provider JSON",
        detail:
          "Because sse.py knows nothing about JSON or [DONE], the exact same parser will handle Anthropic's event: content_block_delta streams and OpenRouter's data-only streams in Stage 3.",
      },
      {
        title: "Trailing '\\r' hold-back prevents phantom event dispatch",
        detail:
          "If a network chunk ends in '\\r' and the next starts with '\\n', consuming '\\r' eagerly makes the following '\\n' look like a blank line and splits one event into two.",
      },
      {
        title: "aclosing() is mandatory for async generators in Python",
        detail:
          "Breaking out of an async for loop does not immediately unwind the generator's async with blocks. Wrapping in contextlib.aclosing() deterministically injects GeneratorExit and closes the HTTP stream.",
      },
      {
        title: "Event gates make async cancellation tests deterministic",
        detail:
          "Using asyncio.Event inside TrackingByteStream pauses the mock stream right after chunk 0 so the test can cancel the consumer task at an exact point without flaky asyncio.sleep() timers.",
      },
    ],
    limitationsAtStage: [
      "Real bug uncovered during audit: in LLMClient.stream(), response.raise_for_status() executes inside async with self._client.stream(...). On HTTP 4xx/5xx, exiting the context manager closes the stream before cli.py calls await e.response.aread(), which raises httpx.StreamClosed.",
      "Minor SSEParser edge cases: value.isdigit() accepts Unicode superscripts like '²', leading UTF-8 BOM is not stripped, and bare-CR streams ending at exact EOF hold the final '\\r'.",
      "Minor client edge cases: 'error' in payload triggers even on {'error': null}, generate() indexes choices[0]['message']['content'] directly, and usage metadata is discarded.",
      "CLI input() blocks the event loop thread and Ctrl+C during a stream cancels the whole REPL task rather than only the current turn.",
    ],
    bridgeToNext:
      "The streaming foundation is solid and verified. Next up is Stage 3: populating src/harness/types.py with Pydantic models and src/harness/provider/ with a ModelProvider Protocol plus OpenRouter, Anthropic, and Ollama adapters that reuse sse.py unchanged.",
    relatedDeepDive: {
      id: "sse-state-machine",
      label: "Inside SSEParser: building a WHATWG wire state machine",
    },
    files: [
      {
        path: "src/harness/sse.py",
        language: "python",
        change: "modified",
        summary: "Provider-agnostic WHATWG SSE incremental parser and async event iterator.",
        code: `from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SSEEvent:

    data: str
    event: str | None = None
    id: str | None = None
    retry: int | None = None


class SSEParser:

    def __init__(self) -> None:
        self._buffer = ""
        self._data_lines: list[str] = []
        self._event: str | None = None
        self._id: str | None = None
        self._retry: int | None = None

    def feed(self, chunk: str) -> list[SSEEvent]:
        """Feed an arbitrary text chunk and return all completed events."""
        self._buffer += chunk
        events: list[SSEEvent] = []

        while True:
            nl_idx = self._buffer.find("\\n")
            cr_idx = self._buffer.find("\\r")

            if cr_idx != -1 and (nl_idx == -1 or cr_idx < nl_idx):
                # Hold back a trailing '\\r' in case the next chunk starts with '\\n'.
                if cr_idx == len(self._buffer) - 1:
                    break
                line = self._buffer[:cr_idx]
                if self._buffer[cr_idx + 1] == "\\n":
                    self._buffer = self._buffer[cr_idx + 2 :]
                else:
                    self._buffer = self._buffer[cr_idx + 1 :]
            elif nl_idx != -1:
                line = self._buffer[:nl_idx]
                self._buffer = self._buffer[nl_idx + 1 :]
            else:
                break

            event = self.feed_line(line)
            if event is not None:
                events.append(event)

        return events

    def feed_line(self, line: str) -> SSEEvent | None:
        """Process a single line (without line ending) and dispatch on blank lines."""
        if line == "":
            return self._dispatch()

        if line.startswith(":"):
            return None

        field, sep, value = line.partition(":")
        if sep:
            value = value.removeprefix(" ")

        if field == "data":
            self._data_lines.append(value)
        elif field == "event":
            self._event = value
        elif field == "id":
            if "\\0" not in value:
                self._id = value
        elif field == "retry" and value.isdigit():
            self._retry = int(value)

        return None

    def _dispatch(self) -> SSEEvent | None:
        if not self._data_lines:
            self._reset_event()
            return None

        event = SSEEvent(
            data="\\n".join(self._data_lines),
            event=self._event,
            id=self._id,
            retry=self._retry,
        )
        self._reset_event()
        return event

    def _reset_event(self) -> None:
        self._data_lines.clear()
        self._event = None
        self._id = None
        self._retry = None


async def iter_sse_events(chunks: AsyncIterator[str]) -> AsyncIterator[SSEEvent]:
    """Yield SSEEvents incrementally from an async iterator of text chunks."""
    parser = SSEParser()
    async for chunk in chunks:
        for event in parser.feed(chunk):
            yield event`,
      },
      {
        path: "src/harness/client.py",
        language: "python",
        change: "modified",
        summary: "Adds StreamError, parse_stream_payload, aclosing(iter_sse_events), and EOF validation.",
        code: `import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from types import TracebackType
from typing import Self

import httpx

from harness.sse import iter_sse_events


class StreamError(Exception):
    """Raised when an LLM response stream fails or terminates unexpectedly."""


def parse_stream_payload(data: str) -> tuple[str | None, bool]:
    """Parse one OpenAI/OpenRouter-style SSE JSON payload.

    Returns \`\`(content_delta, finished)\`\` where:
    - \`\`content_delta\`\` is a non-empty text chunk, or \`\`None\`\` if this event has
      no text (e.g., empty delta or usage-only chunk).
    - \`\`finished\`\` is \`\`True\`\` if the provider signaled a \`\`finish_reason\`\`.

    Raises \`\`StreamError\`\` on malformed JSON or mid-stream API errors.
    """
    try:
        payload = json.loads(data)
    except json.JSONDecodeError as exc:
        raise StreamError(f"Malformed JSON in stream payload: {exc}") from exc

    if not isinstance(payload, dict):
        raise StreamError("Expected JSON object in stream payload.")

    if "error" in payload:
        error = payload["error"]
        if isinstance(error, dict):
            message = error.get("message") or str(error)
        else:
            message = str(error)
        raise StreamError(f"Mid-stream API error: {message}")

    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        # Usage-only or metadata-only chunk (e.g. {"choices": [], "usage": {...}}).
        return None, False

    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return None, False

    finished = first_choice.get("finish_reason") is not None
    delta = first_choice.get("delta")
    if not isinstance(delta, dict):
        return None, finished

    content = delta.get("content")
    if isinstance(content, str) and content != "":
        return content, finished

    return None, finished


class LLMClient:
    def __init__(
        self,
        api_key: str,
        model_id: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float | httpx.Timeout = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model_id = model_id
        self.base_url = base_url
        self.timeout = timeout
        self.transport = transport
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout,
            transport=self.transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def generate(self, messages: list[dict[str, str]]) -> str:
        response = await self._client.post(
            "/chat/completions",
            json={
                "model": self.model_id,
                "stream": False,
                "messages": [
                    {"role": msg["role"], "content": msg["content"]}
                    for msg in messages
                ],
            },
        )
        response.raise_for_status()
        payload = response.json()
        return payload["choices"][0]["message"]["content"]

    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        """Stream assistant text chunks incrementally from the provider.

        Callers that may stop iterating early (e.g. \`\`break\`\`) should wrap this
        generator in \`\`contextlib.aclosing(...)\`\` so the underlying HTTP stream
        is closed deterministically.

        Note: Cancelling a task or closing the stream closes the local HTTP
        connection, but does not necessarily guarantee immediate cancellation
        of inference on the provider's servers.
        """
        completed = False
        async with self._client.stream(
            "POST",
            "/chat/completions",
            json={
                "model": self.model_id,
                "stream": True,
                "messages": [
                    {"role": msg["role"], "content": msg["content"]}
                    for msg in messages
                ],
            },
        ) as response:
            response.raise_for_status()
            async with aclosing(iter_sse_events(response.aiter_text())) as events:
                async for event in events:
                    if event.data.strip() == "[DONE]":
                        completed = True
                        break

                    content, finished = parse_stream_payload(event.data)
                    if finished:
                        completed = True
                    if content is not None:
                        yield content

        if not completed:
            raise StreamError("Stream ended unexpectedly before completion.")`,
      },
      {
        path: "src/harness/cli.py",
        language: "python",
        change: "modified",
        summary: "Wraps streaming in aclosing(), handles CancelledError with partial preservation, and catches StreamError.",
        code: `import asyncio
import os
from contextlib import aclosing

import httpx
from dotenv import load_dotenv

from harness.client import LLMClient, StreamError

    
async def _run() -> None:
    
    load_dotenv()
    try: 
        api_key = os.environ["OPENROUTER_API_KEY"]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(f"Environment variable {e} not found. Please set it in your .env file.")
        return
    messages = []
    async with LLMClient(api_key=api_key, model_id=model_id) as client:
        print(
            "Welcome to the LLM Client. Type your prompt and press Enter. "
            "Type 'exit' to quit."
        )

        while True:
            try:
                prompt = input("\\nEnter your prompt (or 'exit' to quit): ")
            except (KeyboardInterrupt, EOFError):
                print("\\nExiting.")
                break
            if prompt.lower() == "exit":
                break
            messages.append({"role": "user", "content": prompt})
            chunks: list[str] = []
            try:
                print("\\nModel response: ", end="", flush=True)
                async with aclosing(client.stream(messages)) as stream:
                    async for chunk in stream:
                        chunks.append(chunk)
                        print(chunk, end="", flush=True)
                print()
            except asyncio.CancelledError:
                print("\\n[Stream cancelled]")
                if chunks:
                    messages.append({"role": "assistant", "content": "".join(chunks)})
                else:
                    messages.pop()
                raise
            except httpx.TimeoutException:
                print("\\nRequest timed out. Try again.")
                messages.pop()  # undo the failed user message
            except httpx.HTTPStatusError as e:
                await e.response.aread()
                print(f"\\nAPI error {e.response.status_code}: {e.response.text}")
                messages.pop()
            except httpx.RequestError as e:
                print(f"\\nNetwork error: {e}")
                messages.pop()
            except StreamError as e:
                print(f"\\nStream error: {e}")
                messages.pop()
            else:
                # Runs ONLY if no exception occurred in the try block
                messages.append({"role": "assistant", "content": "".join(chunks)})
      
            
def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()`,
      },
      {
        path: "src/harness/__init__.py",
        language: "python",
        change: "modified",
        summary: "Public package exports: LLMClient and StreamError.",
        code: `from harness.client import LLMClient, StreamError

__all__ = ["LLMClient", "StreamError"]`,
      },
      {
        path: "tests/test_sse.py",
        language: "python",
        change: "added",
        summary: "10 deterministic unit tests covering WHATWG SSE framing and chunk splits.",
        code: `import asyncio
from collections.abc import AsyncIterator

from harness.sse import SSEEvent, SSEParser, iter_sse_events


def test_single_data_event() -> None:
    parser = SSEParser()
    events = parser.feed('data: {"text": "hello"}\\n\\n')
    assert events == [SSEEvent(data='{"text": "hello"}')]


def test_optional_space_after_colon() -> None:
    parser = SSEParser()
    events = parser.feed("data:no-space\\n\\ndata:  two-spaces\\n\\n")
    assert events == [
        SSEEvent(data="no-space"),
        SSEEvent(data=" two-spaces"),
    ]


def test_multiline_data_joined_with_newline() -> None:
    parser = SSEParser()
    events = parser.feed("data: line 1\\ndata: line 2\\ndata: line 3\\n\\n")
    assert events == [SSEEvent(data="line 1\\nline 2\\nline 3")]


def test_comments_and_keepalives_ignored() -> None:
    parser = SSEParser()
    events = parser.feed(": OPENROUTER PROCESSING\\n\\n: keepalive\\ndata: ok\\n\\n")
    assert events == [SSEEvent(data="ok")]


def test_event_id_and_retry_fields() -> None:
    parser = SSEParser()
    raw = (
        "event: content_block_delta\\n"
        "id: evt-42\\n"
        "retry: 3000\\n"
        "unknown: ignored\\n"
        "data: payload\\n\\n"
    )
    assert parser.feed(raw) == [
        SSEEvent(
            data="payload",
            event="content_block_delta",
            id="evt-42",
            retry=3000,
        )
    ]


def test_invalid_retry_and_null_id_ignored() -> None:
    parser = SSEParser()
    raw = "id: bad\\0id\\nretry: not-a-number\\ndata: ok\\n\\n"
    assert parser.feed(raw) == [SSEEvent(data="ok", id=None, retry=None)]


def test_crlf_line_endings() -> None:
    parser = SSEParser()
    events = parser.feed("event: ping\\r\\ndata: hello\\r\\ndata: world\\r\\n\\r\\n")
    assert events == [SSEEvent(data="hello\\nworld", event="ping")]


def test_split_across_arbitrary_chunks_including_crlf() -> None:
    parser = SSEParser()
    chunks = ["da", "ta: hel", "lo\\r", "\\n\\r", "\\ndata: [DONE]\\n", "\\n"]
    collected: list[SSEEvent] = []
    for chunk in chunks:
        collected.extend(parser.feed(chunk))

    assert collected == [
        SSEEvent(data="hello"),
        SSEEvent(data="[DONE]"),
    ]


def test_incomplete_trailing_event_is_not_dispatched() -> None:
    parser = SSEParser()
    assert parser.feed("data: partial") == []
    assert parser.feed("\\ndata: still-no-blank-line\\n") == []


def test_iter_sse_events_async() -> None:
    async def fake_chunks() -> AsyncIterator[str]:
        for part in ["event: msg\\n", "data: one\\n\\n", "data: two\\n\\n"]:
            yield part

    async def collect() -> list[SSEEvent]:
        return [event async for event in iter_sse_events(fake_chunks())]

    assert asyncio.run(collect()) == [
        SSEEvent(data="one", event="msg"),
        SSEEvent(data="two"),
    ]`,
      },
      {
        path: "tests/test_client.py",
        language: "python",
        change: "modified",
        summary: "17 pure + MockTransport async tests covering errors, EOF, early break, and cancellation.",
        code: `import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing

import httpx
import pytest

from harness.client import LLMClient, StreamError, parse_stream_payload


class TrackingByteStream(httpx.AsyncByteStream):
    """Async byte stream that records when HTTPX closes it."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        gate: asyncio.Event | None = None,
    ) -> None:
        self._chunks = chunks
        self._gate = gate
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, chunk in enumerate(self._chunks):
            yield chunk
            if index == 0 and self._gate is not None:
                await self._gate.wait()

    async def aclose(self) -> None:
        self.closed = True


# --- Pure payload parser tests ---


def test_parse_valid_content_chunk() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}'
    )
    assert content == "Hello"
    assert finished is False


def test_parse_empty_content_delta_returns_none() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [{"delta": {"role": "assistant", "content": ""}, '
        '"finish_reason": null}]}'
    )
    assert content is None
    assert finished is False


def test_parse_finish_reason_marks_finished() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [{"delta": {}, "finish_reason": "stop"}]}'
    )
    assert content is None
    assert finished is True


def test_parse_usage_only_chunk_returns_none() -> None:
    content, finished = parse_stream_payload(
        '{"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}'
    )
    assert content is None
    assert finished is False


def test_parse_raises_on_malformed_json() -> None:
    with pytest.raises(StreamError, match="Malformed JSON"):
        parse_stream_payload("{not valid json")


def test_parse_raises_on_mid_stream_error() -> None:
    with pytest.raises(StreamError, match="Provider returned error"):
        parse_stream_payload(
            '{"error": {"message": "Provider returned error", "code": 502}}'
        )


# --- Async HTTP client tests (MockTransport) ---


async def test_generate_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Hi!"}}]},
        )

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        result = await client.generate([{"role": "user", "content": "Hello"}])

    assert result == "Hi!"


@pytest.mark.parametrize("status_code", [401, 429, 500])
async def test_generate_http_status_errors(status_code: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "failed"})

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await client.generate([{"role": "user", "content": "Hello"}])

    assert exc_info.value.response.status_code == status_code


async def test_generate_connection_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(httpx.ConnectError):
            await client.generate([{"role": "user", "content": "Hello"}])


async def test_generate_read_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=request)

    transport = httpx.MockTransport(handler)
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(httpx.ReadTimeout):
            await client.generate([{"role": "user", "content": "Hello"}])


async def test_stream_yields_deltas_and_ignores_keepalives_and_usage() -> None:
    raw_stream = TrackingByteStream(
        [
            b": OPENROUTER PROCESSING\\n\\n",
            b'data: {"choices": [{"delta": {"content": ""}, "finish_reason": null}]}\\n\\n',
            b'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\\n\\n',
            b'data: {"choices": [{"delta": {"content": " world"}, "finish_reason": "stop"}]}\\n\\n',
            b'data: {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}\\n\\n',
            b"data: [DONE]\\n\\n",
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        chunks = [
            chunk
            async for chunk in client.stream([{"role": "user", "content": "Hi"}])
        ]

    assert chunks == ["Hello", " world"]
    assert raw_stream.closed is True


async def test_stream_raises_on_interrupted_stream() -> None:
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "Partial"}, "finish_reason": null}]}\\n\\n',
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    received: list[str] = []
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(StreamError, match="ended unexpectedly"):
            async for chunk in client.stream([{"role": "user", "content": "Hi"}]):
                received.append(chunk)

    assert received == ["Partial"]
    assert raw_stream.closed is True


async def test_stream_raises_on_mid_stream_api_error() -> None:
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "Start"}, "finish_reason": null}]}\\n\\n',
            b'data: {"error": {"message": "Upstream overloaded", "code": 503}}\\n\\n',
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    async with LLMClient("test-key", "test-model", transport=transport) as client:
        with pytest.raises(StreamError, match="Upstream overloaded"):
            async for _ in client.stream([{"role": "user", "content": "Hi"}]):
                pass

    assert raw_stream.closed is True


async def test_stream_early_break_with_aclosing_closes_response() -> None:
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "First"}, "finish_reason": null}]}\\n\\n',
            b'data: {"choices": [{"delta": {"content": "Second"}, "finish_reason": "stop"}]}\\n\\n',
            b"data: [DONE]\\n\\n",
        ]
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    received: list[str] = []
    async with (
        LLMClient("test-key", "test-model", transport=transport) as client,
        aclosing(client.stream([{"role": "user", "content": "Hi"}])) as stream,
    ):
        async for chunk in stream:
            received.append(chunk)
            break

    assert received == ["First"]
    assert raw_stream.closed is True


async def test_stream_cancellation_closes_response_and_preserves_partial() -> None:
    gate = asyncio.Event()
    first_chunk_received = asyncio.Event()
    raw_stream = TrackingByteStream(
        [
            b'data: {"choices": [{"delta": {"content": "Hello"}, "finish_reason": null}]}\\n\\n',
            b'data: {"choices": [{"delta": {"content": " never reached"}, "finish_reason": "stop"}]}\\n\\n',
        ],
        gate=gate,
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=raw_stream))
    received: list[str] = []

    async def consume(client: LLMClient) -> None:
        async with aclosing(
            client.stream([{"role": "user", "content": "Hi"}])
        ) as stream:
            async for chunk in stream:
                received.append(chunk)
                first_chunk_received.set()

    async with LLMClient("test-key", "test-model", transport=transport) as client:
        task = asyncio.create_task(consume(client))
        await first_chunk_received.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert received == ["Hello"]
    assert raw_stream.closed is True`,
      },
      {
        path: "pyproject.toml",
        language: "toml",
        change: "modified",
        summary: "Adds pytest-asyncio (asyncio_mode = auto), ruff line-length = 88, and harness.cli:main.",
        code: `[project]
name = "harness"
version = "0.1.0"
description = "Add your description here"
readme = "README.md"
authors = [
    { name = "UltraInstinct21", email = "sarthirajorekar2005@gmail.com" }
]
requires-python = ">=3.14"
dependencies = [
    "dotenv>=0.9.9",
    "httpx>=0.29.0",
    "pydantic>=2.14.4",
]

[project.scripts]
harness = "harness.cli:main"

[build-system]
requires = ["uv_build>=0.13.7,<0.14.0"]
build-backend = "uv_build"

[dependency-groups]
dev = [
    "pytest>=9.2.0",
    "pytest-asyncio>=1.5.0",
    "ruff>=0.17.6",
]

[tool.ruff]
line-length = 88

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"`,
      },
    ],
  },
];
