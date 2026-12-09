import pytest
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
    assert parse_sse_line('data: {"usage": {"tokens": 10}}') is None

