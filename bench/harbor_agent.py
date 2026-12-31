"""Harbor BaseInstalledAgent adapter for Harness."""

from __future__ import annotations

import json
import os
import shlex
import uuid
from pathlib import Path
from typing import Any, ClassVar, override

from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.base import BaseInstalledAgent, with_prompt_template
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext, ModelUsage
from harbor.models.trajectories import (
    Agent as TrajectoryAgent,
)
from harbor.models.trajectories import (
    FinalMetrics,
    Metrics,
    Observation,
    ObservationResult,
    Step,
    ToolCall,
    Trajectory,
)
from harbor.utils.path_safety import write_text_no_follow
from harbor.utils.trajectory_utils import format_trajectory_json

_DEFAULT_GIT_URL = (
    "git+https://github.com/UltraInstinct21/rath-cli.git"
)
_REPO_ROOT = Path(__file__).resolve().parent.parent


def _parse_optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _parse_optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _parse_bool(value: Any, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


class HarnessAgent(BaseInstalledAgent):
    """Run the Harness CLI headlessly inside a Harbor task environment."""

    capabilities: ClassVar[AgentCapabilities] = AgentCapabilities(
        atif=True,
        skills=True,
    )

    _TRACE_FILENAME: ClassVar[str] = "harness_trace.jsonl"
    _STDERR_FILENAME: ClassVar[str] = "harness_stderr.log"

    def __init__(
        self,
        logs_dir: Path,
        *,
        provider: str | None = None,
        context_window: int | str | None = None,
        compact_threshold: float | str | None = None,
        compact_target: float | str | None = None,
        max_output_tokens: int | str | None = None,
        max_turns: int | str | None = None,
        max_tool_calls: int | str | None = None,
        max_duration: float | str | None = None,
        max_total_tokens: int | str | None = None,
        request_timeout: float | str | None = None,
        allow_outside_workspace: bool | str | None = True,
        wheel_path: str | Path | None = None,
        git_url: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(logs_dir, **kwargs)
        self._provider = (provider or os.environ.get("PROVIDER") or "llama_cpp").strip()
        self._context_window = _parse_optional_int(
            context_window
            if context_window is not None
            else os.environ.get("HARNESS_CONTEXT_WINDOW")
        )
        self._compact_threshold = _parse_optional_float(
            compact_threshold
            if compact_threshold is not None
            else os.environ.get("HARNESS_COMPACT_THRESHOLD")
        )
        self._compact_target = _parse_optional_float(
            compact_target
            if compact_target is not None
            else os.environ.get("HARNESS_COMPACT_TARGET")
        )
        self._max_output_tokens = _parse_optional_int(
            max_output_tokens
            if max_output_tokens is not None
            else os.environ.get("HARNESS_MAX_OUTPUT_TOKENS")
        )
        self._max_turns = _parse_optional_int(max_turns)
        self._max_tool_calls = _parse_optional_int(max_tool_calls)
        self._max_duration = _parse_optional_float(
            max_duration
            if max_duration is not None
            else os.environ.get("HARNESS_MAX_DURATION")
        )
        self._max_total_tokens = _parse_optional_int(max_total_tokens)
        self._request_timeout = _parse_optional_float(
            request_timeout
            if request_timeout is not None
            else os.environ.get("LLAMA_CPP_TIMEOUT")
            or os.environ.get("PROVIDER_TIMEOUT")
        )
        self._allow_outside_workspace = _parse_bool(
            allow_outside_workspace, default=True
        )
        self._wheel_path = self._resolve_wheel_path(wheel_path)
        self._git_url = (
            git_url or os.environ.get("HARNESS_GIT_URL") or _DEFAULT_GIT_URL
        )
        self._instruction: str | None = None

    @staticmethod
    def _resolve_wheel_path(wheel_path: str | Path | None) -> Path | None:
        if wheel_path is not None and str(wheel_path).strip():
            candidate = Path(wheel_path).expanduser().resolve()
            if not candidate.is_file():
                raise FileNotFoundError(f"Harness wheel not found: {candidate}")
            return candidate
        env_wheel = os.environ.get("HARNESS_WHEEL_PATH", "").strip()
        if env_wheel:
            candidate = Path(env_wheel).expanduser().resolve()
            if candidate.is_file():
                return candidate
        dist_dir = _REPO_ROOT / "dist"
        if dist_dir.is_dir():
            wheels = sorted(
                dist_dir.glob("rath_cli-*.whl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if wheels:
                return wheels[0]
        return None

    @staticmethod
    @override
    def name() -> str:
        return "rath"

    @override
    def get_version_command(self) -> str | None:
        return "command -v rath >/dev/null 2>&1 && echo 0.1.6"

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        if await self.is_requested_version_installed(environment):
            return

        deps: tuple[str, ...] = (
            ("curl", "ca_certificates")
            if self._wheel_path is not None
            else ("curl", "ca_certificates", "git")
        )
        await self.ensure_system_dependencies(environment, deps)

        install_target: str
        if self._wheel_path is not None:
            remote_wheel = f"/tmp/{self._wheel_path.name}"
            await environment.upload_file(self._wheel_path, remote_wheel)
            install_target = shlex.quote(remote_wheel)
        else:
            install_target = shlex.quote(self._git_url)

        await self.exec_as_root(
            environment,
            command=(
                'export PATH="/root/.local/bin:$PATH"; '
                "if ! command -v uv >/dev/null 2>&1; then "
                "curl -LsSf https://astral.sh/uv/install.sh | sh; "
                "fi && "
                f"uv tool install --force --python 3.14 {install_target} && "
                "ln -sf /root/.local/bin/rath /usr/local/bin/rath"
            ),
        )

    def _effective_model_name(self) -> str:
        raw = (
            self.model_name or os.environ.get("MODEL_ID") or "qwen4-35b-l4"
        ).strip()
        prefix = f"{self._provider}/"
        if raw.lower().startswith(prefix.lower()):
            return raw[len(prefix) :]
        return raw

    def _runtime_env(self) -> dict[str, str]:
        env: dict[str, str] = {"PROVIDER": self._provider}
        passthrough = (
            "LLAMA_CPP_BASE_URL",
            "LLAMA_CPP_API_KEY",
            "LLAMA_CPP_TIMEOUT",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "OPENROUTER_API_KEY",
            "OPENCODE_ZEN_API_KEY",
            "PROVIDER_TIMEOUT",
        )
        for key in passthrough:
            val = self._get_env(key)
            if val:
                env[key] = val
        if self._provider == "llama_cpp" and "LLAMA_CPP_BASE_URL" not in env:
            raise ValueError(
                "LLAMA_CPP_BASE_URL must be set in the host environment (or via --ae) "
                "when running HarnessAgent with provider='llama_cpp'."
            )
        return env

    def _build_cli_args(self) -> list[str]:
        args = [
            "rath",
            "--provider",
            self._provider,
            "-m",
            self._effective_model_name(),
            "--permission-mode",
            "unrestricted",
            "--output",
            "jsonl",
        ]
        if self._allow_outside_workspace:
            args.append("--allow-outside-workspace")
        if self._context_window is not None:
            args.extend(["--context-window", str(self._context_window)])
        if self._compact_threshold is not None:
            args.extend(["--compact-threshold", str(self._compact_threshold)])
        if self._compact_target is not None:
            args.extend(["--compact-target", str(self._compact_target)])
        if self._max_output_tokens is not None:
            args.extend(["--max-output-tokens", str(self._max_output_tokens)])
        if self._max_turns is not None:
            args.extend(["--max-turns", str(self._max_turns)])
        if self._max_tool_calls is not None:
            args.extend(["--max-tool-calls", str(self._max_tool_calls)])
        if self._max_duration is not None:
            args.extend(["--max-duration", str(self._max_duration)])
        if self._max_total_tokens is not None:
            args.extend(["--max-total-tokens", str(self._max_total_tokens)])
        if self._request_timeout is not None:
            args.extend(["--request-timeout", str(self._request_timeout)])
        return args

    @override
    @with_prompt_template
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        self._instruction = instruction
        env = self._runtime_env()

        instruction_path = f"/tmp/harness-instruction-{uuid.uuid4().hex}.txt"
        await self._upload_config_text(
            environment,
            content=instruction,
            remote_path=instruction_path,
            filename="instruction.txt",
        )

        trace_path = (self.environment_logs_dir / self._TRACE_FILENAME).as_posix()
        stderr_path = (self.environment_logs_dir / self._STDERR_FILENAME).as_posix()
        cli_cmd = shlex.join(self._build_cli_args())

        # Exit code 2 (EXIT_BUDGET) means a user-configured cap (e.g. --max-duration)
        # stopped the agent cleanly; allow Harbor to grade container state instead of
        # aborting with NonZeroAgentExitCodeError.
        skills_setup = ""
        if self.skills_dir:
            skills_setup = (
                f"mkdir -p ~/.config/rath/skills && "
                f"cp -r {shlex.quote(self.skills_dir)}/* ~/.config/rath/skills/ 2>/dev/null || true; "
            )
        # Harden transient DNS/ngrok/5xx retries (~60s total backoff) so brief network blips
        # don't abort multi-minute benchmark trials.
        retry_setup = (
            "mkdir -p ~/.config/rath && "
            "if [ ! -f ~/.config/rath/config.toml ]; then "
            "printf '[retry]\\nmax_retries = 6\\nbase_delay = 1.0\\nmax_delay = 30.0\\n' "
            "> ~/.config/rath/config.toml; fi; "
        )
        command = (
            f'export PATH="/usr/local/bin:/root/.local/bin:$PATH"; '
            f"{retry_setup}"
            f"{skills_setup}"
            f"{cli_cmd} < {shlex.quote(instruction_path)} "
            f"> {shlex.quote(trace_path)} 2> {shlex.quote(stderr_path)}; "
            f'rc=$?; if [ "$rc" -eq 2 ]; then exit 0; else exit "$rc"; fi'
        )
        await self.exec_as_agent(environment, command=command, env=env)

    def _parse_trace_events(self) -> list[dict[str, Any]]:
        trace_file = self.logs_dir / self._TRACE_FILENAME
        if not trace_file.is_file():
            return []
        events: list[dict[str, Any]] = []
        for raw_line in trace_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                events.append(parsed)
        return events

    def _convert_events_to_trajectory(
        self, events: list[dict[str, Any]]
    ) -> tuple[Trajectory | None, dict[str, Any]]:
        if not events:
            return None, {}

        session_id = "unknown"
        model_name = self._effective_model_name()
        steps: list[Step] = []
        meta: dict[str, Any] = {
            "turns": 0,
            "tool_calls": 0,
            "compactions": 0,
            "stop_reason": None,
            "error": None,
        }

        if self._instruction:
            steps.append(Step(step_id=1, source="user", message=self._instruction))

        # Accumulate per-turn data keyed by turn number
        turn_messages: dict[int, dict[str, Any]] = {}
        turn_observations: dict[int, list[ObservationResult]] = {}
        turn_usage: dict[int, dict[str, Any]] = {}
        total_prompt = 0
        total_completion = 0

        for ev in events:
            etype = ev.get("type")
            if etype == "run_started":
                session_id = str(ev.get("session_id") or session_id)
                model_name = str(ev.get("model") or model_name)
            elif etype == "context_compacted":
                meta["compactions"] += 1
            elif etype == "usage_updated":
                turn = int(ev.get("turn") or 0)
                if isinstance(ev.get("turn_usage"), dict):
                    turn_usage[turn] = ev["turn_usage"]
                total = ev.get("total_usage")
                if isinstance(total, dict):
                    total_prompt = int(total.get("prompt_tokens") or total_prompt)
                    total_completion = int(
                        total.get("completion_tokens") or total_completion
                    )
            elif etype == "message_completed":
                turn = int(ev.get("turn") or 0)
                turn_messages[turn] = ev
                meta["turns"] = max(meta["turns"], turn)
            elif etype == "tool_execution_completed":
                turn = int(ev.get("turn") or 0)
                meta["tool_calls"] += 1
                result = ev.get("result") or {}
                turn_observations.setdefault(turn, []).append(
                    ObservationResult(
                        source_call_id=result.get("tool_call_id"),
                        content=str(result.get("content") or ""),
                        extra={"is_error": True} if result.get("is_error") else None,
                    )
                )
            elif etype == "run_completed":
                meta["stop_reason"] = ev.get("stop_reason")
                meta["turns"] = max(meta["turns"], int(ev.get("turns") or 0))
                total = ev.get("total_usage")
                if isinstance(total, dict):
                    total_prompt = int(total.get("prompt_tokens") or total_prompt)
                    total_completion = int(
                        total.get("completion_tokens") or total_completion
                    )
            elif etype == "run_failed":
                meta["stop_reason"] = "failed"
                meta["error"] = ev.get("error")

        for turn in sorted(turn_messages):
            ev = turn_messages[turn]
            msg = ev.get("message") or {}
            blocks = msg.get("content") or []
            text_parts: list[str] = []
            tool_calls: list[ToolCall] = []
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text" and block.get("text"):
                    text_parts.append(str(block["text"]))
                elif btype == "tool_call":
                    args = block.get("arguments")
                    if not isinstance(args, dict):
                        args = {"value": args} if args is not None else {}
                    tool_calls.append(
                        ToolCall(
                            tool_call_id=str(block.get("id") or ""),
                            function_name=str(block.get("name") or ""),
                            arguments=args,
                        )
                    )

            usage = turn_usage.get(turn)
            metrics = None
            if usage:
                metrics = Metrics(
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                )

            obs_results = turn_observations.get(turn)
            if obs_results:
                valid_call_ids = {tc.tool_call_id for tc in tool_calls if tc.tool_call_id}
                sanitized_obs: list[ObservationResult] = []
                for obs in obs_results:
                    if obs.source_call_id is not None and obs.source_call_id not in valid_call_ids:
                        extra = {**(obs.extra or {}), "unmatched_call_id": obs.source_call_id}
                        obs = ObservationResult(
                            source_call_id=None,
                            content=obs.content,
                            extra=extra,
                        )
                    sanitized_obs.append(obs)
                obs_results = sanitized_obs

            step_kwargs: dict[str, Any] = {
                "step_id": len(steps) + 1,
                "source": "agent",
                "message": "\n".join(text_parts),
                "model_name": model_name,
                "llm_call_count": 1,
            }
            if tool_calls:
                step_kwargs["tool_calls"] = tool_calls
            if obs_results:
                step_kwargs["observation"] = Observation(results=obs_results)
            if metrics is not None:
                step_kwargs["metrics"] = metrics
            steps.append(Step(**step_kwargs))

        if not steps:
            return None, meta

        final_metrics = FinalMetrics(
            total_prompt_tokens=total_prompt or None,
            total_completion_tokens=total_completion or None,
            total_steps=len(steps),
        )
        meta["_total_prompt_tokens"] = total_prompt
        meta["_total_completion_tokens"] = total_completion
        trajectory = Trajectory(
            schema_version="ATIF-v1.7",
            session_id=session_id,
            agent=TrajectoryAgent(
                name=self.name(),
                version=self.version() or "0.1.0",
                model_name=model_name,
            ),
            steps=steps,
            final_metrics=final_metrics,
        )
        return trajectory, meta

    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        events = self._parse_trace_events()
        if not events:
            return

        trajectory: Trajectory | None = None
        meta: dict[str, Any] = {}
        try:
            trajectory, meta = self._convert_events_to_trajectory(events)
        except Exception as exc:  # noqa: BLE001 — never fail a Harbor trial over ATIF formatting
            self.logger.warning(
                "Failed to convert Harness trace to ATIF trajectory: %s", exc
            )
            meta = {"trajectory_error": str(exc)}

        in_tok = int(meta.pop("_total_prompt_tokens", 0) or 0)
        out_tok = int(meta.pop("_total_completion_tokens", 0) or 0)
        context.metadata = {**(context.metadata or {}), **meta}

        if trajectory is not None:
            trajectory_path = self.logs_dir / "trajectory.json"
            try:
                write_text_no_follow(
                    trajectory_path, format_trajectory_json(trajectory.to_json_dict())
                )
            except OSError as exc:
                self.logger.debug(
                    "Failed to write trajectory file %s: %s", trajectory_path, exc
                )
            if trajectory.final_metrics:
                fm = trajectory.final_metrics
                in_tok = fm.total_prompt_tokens or in_tok
                out_tok = fm.total_completion_tokens or out_tok

        if in_tok or out_tok:
            context.n_input_tokens = in_tok
            context.n_output_tokens = out_tok
            context.model_usage = {
                self._effective_model_name(): ModelUsage(
                    n_input_tokens=in_tok,
                    n_output_tokens=out_tok,
                )
            }
