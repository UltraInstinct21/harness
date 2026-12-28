"""Stdio CLI entry point (``rath-acp``) for running Rath as an ACP agent."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any, cast

import acp
from dotenv import load_dotenv
from pydantic import ValidationError

from rath_cli.acp.agent import HarnessAcpAgent
from rath_cli.acp.mapping import VALID_ACP_MODES
from rath_cli.auth import AuthStore, default_auth_path, legacy_auth_path
from rath_cli.cli.app import _API_KEY_ENV, _provider_config, resolve_provider_and_model
from rath_cli.config import load_config
from rath_cli.observability import configure_logging
from rath_cli.provider import create_default_registry


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="rath-acp",
        description="Run Rath as an Agent Client Protocol (ACP) stdio agent.",
    )
    parser.add_argument("--model", "-m", default=None, help="Model ID or provider/model.")
    parser.add_argument("--provider", default=None, help="Explicit provider name.")
    parser.add_argument(
        "--permission-mode",
        default=None,
        choices=sorted(VALID_ACP_MODES),
        help="Default permission mode for ACP sessions.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to user configuration TOML file.",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Structured log level (never written to stdout).",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Write structured JSONL logs to this file.",
    )
    parser.add_argument(
        "--allow-outside-workspace",
        action="store_true",
        help="Allow file tools to access paths outside each session cwd.",
    )
    return parser.parse_args(argv)


async def _serve(args: argparse.Namespace) -> None:
    load_dotenv()

    cli_overrides: dict[str, Any] = {}
    defaults_override: dict[str, Any] = {}
    if args.provider is not None:
        defaults_override["provider"] = args.provider
    if args.model is not None:
        defaults_override["model"] = args.model
    if defaults_override:
        cli_overrides["defaults"] = defaults_override
    if args.permission_mode is not None:
        cli_overrides["permissions"] = {"mode": args.permission_mode}
    logging_override: dict[str, Any] = {}
    if args.log_level is not None:
        logging_override["level"] = args.log_level
    if args.log_file is not None:
        logging_override["file"] = str(args.log_file)
    if logging_override:
        cli_overrides["logging"] = logging_override

    loaded = load_config(
        user_config_path=args.config.expanduser() if args.config is not None else None,
        env=os.environ,
        cli_overrides=cli_overrides,
    )
    cfg = loaded.config

    auth_store = AuthStore(
        default_auth_path(os.environ),
        fallback_path=legacy_auth_path(os.environ),
    )
    secrets = tuple(
        dict.fromkeys(
            s
            for s in (
                *(os.environ.get(name, "").strip() for name in _API_KEY_ENV.values()),
                *auth_store.all_secrets(),
            )
            if s
        )
    )
    # stdout is strictly reserved for ACP JSON-RPC frames; log to file or stderr only.
    configure_logging(
        level=cfg.logging.level,
        log_file=cfg.logging.file,
        stderr=cfg.logging.stderr,
        secrets=secrets,
    )

    provider_name, model_id, api_key = resolve_provider_and_model(
        model_arg=cfg.defaults.model,
        provider_arg=cfg.defaults.provider,
        env=os.environ,
        auth_store=auth_store,
    )
    registry = create_default_registry()
    provider = registry.create(
        _provider_config(
            provider_name,
            api_key,
            os.environ,
            endpoint=cfg.providers.get(provider_name),
            default_timeout=cfg.defaults.request_timeout,
        )
    )

    acp_agent = HarnessAcpAgent(
        provider=provider,
        provider_name=provider_name,
        model_id=model_id,
        config=cfg,
        permission_mode=cfg.permissions.mode,
        secrets=secrets,
        allow_outside_workspace=args.allow_outside_workspace,
    )
    try:
        await acp.run_agent(cast(acp.Agent, acp_agent))
    finally:
        await acp_agent.aclose()


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    try:
        asyncio.run(_serve(args))
    except (ValueError, OSError, ValidationError) as exc:
        print(f"rath-acp error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    except KeyboardInterrupt:
        raise SystemExit(130) from None
