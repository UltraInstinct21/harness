"""Markdown-based skill discovery, metadata indexing, global management, and loading."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from rath_cli.tools.base import Tool

SkillSource = Literal["user", "workspace", "custom"]

MAX_SKILL_BYTES = 16_384
MAX_SKILL_RESOURCES = 50
MAX_SKILL_RESOURCE_BYTES = 2 * 1024 * 1024

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_SKILL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_GITHUB_SHORTHAND_RE = re.compile(
    r"^github:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:@([A-Za-z0-9_./-]+))?$"
)


@dataclass(frozen=True, slots=True)
class SkillMetadata:
    """Lightweight catalog metadata parsed from a skill's ``SKILL.md``."""

    name: str
    description: str
    path: Path
    root: Path
    source: SkillSource
    resources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    """Full on-demand instructions for an activated skill."""

    metadata: SkillMetadata
    instructions: str
    truncated: bool = False

    def render_prompt_block(self) -> str:
        """Format skill instructions with explicit source and trust framing."""
        header = (
            f"Skill '{self.metadata.name}' ({self.metadata.source} instructions). "
            "Follow only where consistent with the task, system instructions, and permissions."
        )
        parts = [header, "", self.instructions]
        if self.metadata.resources:
            parts.append("")
            parts.append(
                "Supporting resources in "
                f"{self.metadata.root}: "
                + ", ".join(self.metadata.resources)
            )
        return "\n".join(parts)


def default_user_skills_dir(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
) -> Path:
    """Return the platform-appropriate user skills directory for Rath."""
    env_map = env if env is not None else os.environ
    explicit = (
        env_map.get("RATH_SKILLS_DIR", "").strip()
        or env_map.get("HARNESS_SKILLS_DIR", "").strip()
    )
    if explicit:
        return Path(explicit).expanduser()

    plat = platform if platform is not None else sys.platform
    if plat == "darwin":
        return Path.home() / "Library" / "Application Support" / "rath" / "skills"
    if plat == "win32":
        appdata = env_map.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "rath" / "skills"

    xdg = env_map.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "rath" / "skills"


def parse_skill_markdown(
    text: str,
    *,
    fallback_name: str,
) -> tuple[str, str, str]:
    """Parse ``(name, description, body)`` from a ``SKILL.md`` document."""
    name = fallback_name.strip()
    description = ""
    body = text

    match = _FRONTMATTER_RE.match(text)
    if match:
        frontmatter = match.group(1)
        body = text[match.end() :]
        for raw_line in frontmatter.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            key, _, val = line.partition(":")
            key_norm = key.strip().lower()
            val_clean = val.strip().strip('"').strip("'").strip()
            if key_norm == "name" and val_clean:
                name = val_clean
            elif key_norm == "description" and val_clean:
                description = val_clean

    body = body.strip()
    if not description:
        for line in body.splitlines():
            stripped = line.strip().lstrip("#").strip()
            if stripped:
                description = stripped[:160]
                break
    if not description:
        description = f"Skill '{name}'"

    return name, description, body


def _discover_resources(skill_dir: Path) -> tuple[str, ...]:
    """List regular non-symlink supporting files inside ``skill_dir``."""
    root = skill_dir.resolve()
    found: list[str] = []
    for entry in sorted(root.rglob("*")):
        if len(found) >= MAX_SKILL_RESOURCES:
            break
        if entry.is_symlink() or not entry.is_file():
            continue
        if entry.name == "SKILL.md" and entry.parent == root:
            continue
        try:
            rel = entry.resolve().relative_to(root)
        except ValueError:
            continue
        if any(part.startswith(".") for part in rel.parts):
            continue
        found.append(rel.as_posix())
    return tuple(found)


def _read_bounded_utf8(path: Path, max_bytes: int = MAX_SKILL_BYTES) -> tuple[str, bool]:
    with path.open("rb") as fh:
        raw = fh.read(max_bytes + 1)
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    if truncated:
        text = text.rstrip() + "\n\n[truncated]"
    return text, truncated


class SkillRegistry:
    """Discovers skill metadata lazily and loads full instructions only on demand."""

    def __init__(self) -> None:
        self._skills: dict[str, SkillMetadata] = {}

    def register(self, metadata: SkillMetadata, *, overwrite: bool = True) -> None:
        key = metadata.name.strip().lower()
        if key in self._skills and not overwrite:
            return
        self._skills[key] = metadata

    def replace_from(self, other: SkillRegistry) -> None:
        """Replace all registered skills in-place from another ``SkillRegistry``."""
        self._skills = dict(other._skills)

    def add_directory(
        self,
        directory: Path,
        *,
        source: SkillSource = "custom",
        overwrite: bool = True,
    ) -> list[SkillMetadata]:
        """Discover immediate ``<subdir>/SKILL.md`` entries inside ``directory``."""
        if not directory.is_dir() or directory.is_symlink():
            return []

        discovered: list[SkillMetadata] = []
        base = directory.resolve()
        for child in sorted(base.iterdir(), key=lambda p: p.name):
            if child.is_symlink() or not child.is_dir():
                continue
            skill_file = child / "SKILL.md"
            if skill_file.is_symlink() or not skill_file.is_file():
                continue
            try:
                raw_text, _ = _read_bounded_utf8(skill_file, max_bytes=4096)
            except OSError:
                continue
            name, description, _ = parse_skill_markdown(
                raw_text, fallback_name=child.name
            )
            meta = SkillMetadata(
                name=name,
                description=description,
                path=skill_file.resolve(),
                root=child.resolve(),
                source=source,
                resources=_discover_resources(child),
            )
            self.register(meta, overwrite=overwrite)
            discovered.append(meta)
        return discovered

    @classmethod
    def discover(
        cls,
        *,
        workspace: Path | None = None,
        user_dir: Path | None = None,
        extra_dirs: Sequence[Path] = (),
        env: Mapping[str, str] | None = None,
    ) -> SkillRegistry:
        """Discover skills across user, workspace, and optional extra directories."""
        registry = cls()
        resolved_user = user_dir if user_dir is not None else default_user_skills_dir(env)
        registry.add_directory(resolved_user, source="user", overwrite=True)

        if workspace is not None:
            ws = workspace.resolve()
            registry.add_directory(ws / "skills", source="workspace", overwrite=True)
            registry.add_directory(
                ws / ".rath" / "skills", source="workspace", overwrite=True
            )

        for directory in extra_dirs:
            registry.add_directory(directory, source="custom", overwrite=True)

        return registry

    def list_skills(self) -> list[SkillMetadata]:
        return sorted(self._skills.values(), key=lambda s: s.name.lower())

    def get(self, name: str) -> SkillMetadata | None:
        return self._skills.get(name.strip().lower())

    def __len__(self) -> int:
        return len(self._skills)

    def __contains__(self, name: str) -> bool:
        return name.strip().lower() in self._skills

    def load(self, name: str) -> LoadedSkill:
        """Load the full instructions for ``name`` on demand."""
        meta = self.get(name)
        if meta is None:
            available = ", ".join(s.name for s in self.list_skills()) or "<none>"
            raise KeyError(f"Unknown skill {name!r}. Available skills: {available}")
        if meta.path.is_symlink() or not meta.path.is_file():
            raise ValueError(f"Skill file for {meta.name!r} is no longer readable.")

        raw_text, truncated = _read_bounded_utf8(meta.path, max_bytes=MAX_SKILL_BYTES)
        _, _, body = parse_skill_markdown(raw_text, fallback_name=meta.name)
        return LoadedSkill(metadata=meta, instructions=body, truncated=truncated)

    def format_catalog(self) -> str:
        """Return a compact metadata-only index suitable for display or tool docs."""
        skills = self.list_skills()
        if not skills:
            return "No skills discovered."
        return "\n".join(
            f"- {s.name} ({s.source}): {s.description}" for s in skills
        )


class LoadSkillArgs(BaseModel):
    """Arguments for dynamically loading a skill's instructions on demand."""

    name: str = Field(
        min_length=1,
        description="Name of the skill to load from the available skills list.",
    )


def make_load_skill_tool(
    registry: SkillRegistry,
    *,
    on_activate: Callable[[LoadedSkill], None] | None = None,
) -> Tool:
    """Create the read-only ``load_skill`` tool for dynamic model skill loading."""
    skills = registry.list_skills()
    if skills:
        listing = "; ".join(f"{s.name} ({s.description})" for s in skills)
        description = (
            "Load the full instructions of a specialized Markdown skill on demand. "
            f"Available skills: {listing}"
        )
    else:
        description = (
            "Load the full instructions of a specialized Markdown skill on demand."
        )

    def _handle(args: LoadSkillArgs) -> str:
        try:
            loaded = registry.load(args.name)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(str(exc)) from exc
        if on_activate is not None:
            on_activate(loaded)
        return loaded.render_prompt_block()

    return Tool(
        name="load_skill",
        description=description,
        args_model=LoadSkillArgs,
        handler=_handle,
    )


def validate_skill_name(name: str) -> str:
    """Validate and return a filesystem-safe global skill slug."""
    cleaned = name.strip()
    if not cleaned or cleaned in (".", "..") or not _SKILL_NAME_RE.match(cleaned):
        raise ValueError(
            "Skill name must be 1-64 characters starting with a letter or digit "
            "(allowed: letters, digits, '.', '_', '-')."
        )
    return cleaned


def _format_frontmatter_value(value: str) -> str:
    single_line = " ".join(value.splitlines()).strip()
    if not single_line:
        return '""'
    if any(ch in single_line for ch in (":", "#", '"', "'", "[", "]", "{", "}")):
        return json.dumps(single_line)
    return single_line


def _write_atomic_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".skill-", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _resolve_global_skills_root(
    skills_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    root = (
        skills_dir.expanduser()
        if skills_dir is not None
        else default_user_skills_dir(env)
    )
    if root.is_symlink():
        raise OSError(f"Refusing to manage skills in symlinked directory: {root}")
    return root


def _metadata_for_user_skill_dir(skill_dir: Path) -> SkillMetadata:
    skill_file = skill_dir / "SKILL.md"
    raw_text, _ = _read_bounded_utf8(skill_file, max_bytes=4096)
    parsed_name, description, _ = parse_skill_markdown(
        raw_text, fallback_name=skill_dir.name
    )
    return SkillMetadata(
        name=parsed_name,
        description=description,
        path=skill_file.resolve(),
        root=skill_dir.resolve(),
        source="user",
        resources=_discover_resources(skill_dir),
    )


def create_global_skill(
    name: str,
    description: str,
    instructions: str,
    *,
    skills_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    overwrite: bool = False,
) -> SkillMetadata:
    """Create or update a global Markdown skill in the user skills directory."""
    slug = validate_skill_name(name)
    clean_desc = " ".join(description.splitlines()).strip()
    if not clean_desc:
        raise ValueError("Skill description cannot be empty.")
    clean_body = instructions.strip()
    if not clean_body:
        raise ValueError("Skill instructions cannot be empty.")

    root = _resolve_global_skills_root(skills_dir, env)
    root.mkdir(parents=True, exist_ok=True)
    skill_dir = root / slug
    if skill_dir.is_symlink():
        raise OSError(f"Refusing to write into symlinked skill directory: {skill_dir}")
    if skill_dir.exists() and not overwrite:
        raise FileExistsError(
            f"Global skill {slug!r} already exists at {skill_dir}."
        )
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_file = skill_dir / "SKILL.md"
    if skill_file.is_symlink():
        raise OSError(f"Refusing to write to symlinked skill file: {skill_file}")

    doc = (
        "---\n"
        f"name: {_format_frontmatter_value(slug)}\n"
        f"description: {_format_frontmatter_value(clean_desc)}\n"
        "---\n\n"
        f"{clean_body}\n"
    )
    _write_atomic_text(skill_file, doc)
    return _metadata_for_user_skill_dir(skill_dir)


def _copy_skill_directory(
    src_dir: Path,
    *,
    target_root: Path,
    name_override: str | None = None,
    overwrite: bool = True,
) -> SkillMetadata:
    src_resolved = src_dir.resolve()
    skill_file = src_resolved / "SKILL.md"
    if skill_file.is_symlink() or not skill_file.is_file():
        raise ValueError(f"No readable SKILL.md found in {src_dir}.")

    raw_text, _ = _read_bounded_utf8(skill_file, max_bytes=4096)
    parsed_name, _, _ = parse_skill_markdown(raw_text, fallback_name=src_resolved.name)
    raw_slug = (name_override or parsed_name or src_resolved.name).strip()
    slug = validate_skill_name(re.sub(r"[^a-zA-Z0-9._-]+", "-", raw_slug).strip("-.") or "skill")

    target_root.mkdir(parents=True, exist_ok=True)
    dest_dir = target_root / slug
    if dest_dir.is_symlink():
        raise OSError(f"Refusing to overwrite symlinked skill directory: {dest_dir}")
    if dest_dir.exists() and not overwrite:
        raise FileExistsError(f"Global skill {slug!r} already exists at {dest_dir}.")

    # Copy into a staging directory inside target_root before replacing dest_dir.
    staging = Path(tempfile.mkdtemp(prefix=f".skill-import-{slug}-", dir=str(target_root)))
    try:
        shutil.copy2(skill_file, staging / "SKILL.md")
        copied_resources = 0
        for entry in sorted(src_resolved.rglob("*")):
            if copied_resources >= MAX_SKILL_RESOURCES:
                break
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.name == "SKILL.md" and entry.parent == src_resolved:
                continue
            try:
                rel = entry.resolve().relative_to(src_resolved)
            except ValueError:
                continue
            if any(part.startswith(".") for part in rel.parts):
                continue
            try:
                if entry.stat().st_size > MAX_SKILL_RESOURCE_BYTES:
                    continue
            except OSError:
                continue
            out_path = staging / rel
            out_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(entry, out_path)
            copied_resources += 1

        if dest_dir.exists():
            shutil.rmtree(dest_dir)
        staging.rename(dest_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return _metadata_for_user_skill_dir(dest_dir)


def _discover_skill_dirs_in_source(base_dir: Path) -> list[Path]:
    """Find one or more skill directories inside a local folder or cloned git repo."""
    resolved = base_dir.resolve()
    if (resolved / "SKILL.md").is_file() and not (resolved / "SKILL.md").is_symlink():
        return [resolved]

    found: list[Path] = []
    seen: set[Path] = set()
    candidate_roots = (
        resolved,
        resolved / "skills",
        resolved / ".rath" / "skills",
        resolved / ".agents" / "skills",
        resolved / ".claude" / "skills",
    )
    for parent in candidate_roots:
        if not parent.is_dir() or parent.is_symlink():
            continue
        for child in sorted(parent.iterdir(), key=lambda p: p.name):
            if child.is_symlink() or not child.is_dir():
                continue
            if child.name.startswith("."):
                continue
            skill_md = child / "SKILL.md"
            if skill_md.is_symlink() or not skill_md.is_file():
                continue
            child_resolved = child.resolve()
            if child_resolved not in seen:
                seen.add(child_resolved)
                found.append(child_resolved)
    return found


def _parse_git_source(source: str) -> tuple[str, str | None] | None:
    cleaned = source.strip()
    gh_match = _GITHUB_SHORTHAND_RE.match(cleaned)
    if gh_match:
        repo = gh_match.group(1)
        if not repo.endswith(".git"):
            repo = f"{repo}.git"
        return f"https://github.com/{repo}", gh_match.group(2)
    if cleaned.startswith(("https://", "http://", "ssh://", "git@")):
        return cleaned, None
    return None


def install_global_skill(
    source: str,
    *,
    skills_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    name_override: str | None = None,
    overwrite: bool = True,
) -> list[SkillMetadata]:
    """Install one or more global skills from a local path or Git repository URL."""
    cleaned = source.strip()
    if not cleaned:
        raise ValueError("Provide a local directory, SKILL.md path, or Git URL.")

    target_root = _resolve_global_skills_root(skills_dir, env)

    git_spec = _parse_git_source(cleaned)
    if git_spec is not None:
        url, ref = git_spec
        if shutil.which("git") is None:
            raise RuntimeError("git is required to install skills from a URL.")
        with tempfile.TemporaryDirectory(prefix="rath-skill-clone-") as tmp_dir:
            cmd = ["git", "clone", "--depth", "1", "--single-branch"]
            if ref:
                cmd.extend(["--branch", ref])
            cmd.extend(["--", url, tmp_dir])
            clone_env = dict(os.environ)
            clone_env["GIT_TERMINAL_PROMPT"] = "0"
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,
                env=clone_env,
                check=False,
            )
            if proc.returncode != 0:
                err_msg = (proc.stderr or proc.stdout or "git clone failed").strip()
                raise RuntimeError(f"Failed to clone {url}: {err_msg}")
            skill_dirs = _discover_skill_dirs_in_source(Path(tmp_dir))
            if not skill_dirs:
                raise ValueError(f"No SKILL.md files found in repository {url}.")
            if name_override and len(skill_dirs) > 1:
                raise ValueError(
                    "Cannot apply a single name override when repository contains multiple skills."
                )
            return [
                _copy_skill_directory(
                    d,
                    target_root=target_root,
                    name_override=name_override,
                    overwrite=overwrite,
                )
                for d in skill_dirs
            ]

    local_path = Path(cleaned).expanduser()
    if not local_path.exists():
        raise FileNotFoundError(f"Skill path not found: {local_path}")
    if local_path.is_symlink():
        raise ValueError(f"Refusing to import symlinked path: {local_path}")

    if local_path.is_file():
        if local_path.suffix.lower() != ".md":
            raise ValueError("Single-file skill import expects a Markdown (.md) file.")
        raw_text, _ = _read_bounded_utf8(local_path, max_bytes=MAX_SKILL_BYTES)
        fallback = (
            local_path.parent.name
            if local_path.name.upper() == "SKILL.MD"
            else local_path.stem
        )
        parsed_name, _, _ = parse_skill_markdown(raw_text, fallback_name=fallback)
        raw_slug = (name_override or parsed_name or fallback).strip()
        slug = validate_skill_name(
            re.sub(r"[^a-zA-Z0-9._-]+", "-", raw_slug).strip("-.") or "skill"
        )
        target_root.mkdir(parents=True, exist_ok=True)
        dest_dir = target_root / slug
        if dest_dir.is_symlink():
            raise OSError(f"Refusing to overwrite symlinked skill directory: {dest_dir}")
        if dest_dir.exists() and not overwrite:
            raise FileExistsError(
                f"Global skill {slug!r} already exists at {dest_dir}."
            )
        dest_dir.mkdir(parents=True, exist_ok=True)
        _write_atomic_text(dest_dir / "SKILL.md", raw_text)
        return [_metadata_for_user_skill_dir(dest_dir)]

    skill_dirs = _discover_skill_dirs_in_source(local_path)
    if not skill_dirs:
        raise ValueError(f"No SKILL.md found in {local_path}.")
    if name_override and len(skill_dirs) > 1:
        raise ValueError(
            "Cannot apply a single name override when folder contains multiple skills."
        )
    return [
        _copy_skill_directory(
            d,
            target_root=target_root,
            name_override=name_override,
            overwrite=overwrite,
        )
        for d in skill_dirs
    ]


def remove_global_skill(
    name: str,
    *,
    skills_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Delete a global skill directory from the user skills directory."""
    root = _resolve_global_skills_root(skills_dir, env)
    if not root.is_dir():
        raise KeyError(f"Global skill {name!r} not found.")

    resolved_root = root.resolve()
    target_key = name.strip().lower()
    matched_dir: Path | None = None

    for child in sorted(resolved_root.iterdir(), key=lambda p: p.name):
        if child.is_symlink() or not child.is_dir():
            continue
        skill_file = child / "SKILL.md"
        if child.name.lower() == target_key:
            matched_dir = child
            break
        if skill_file.is_file() and not skill_file.is_symlink():
            try:
                raw_text, _ = _read_bounded_utf8(skill_file, max_bytes=4096)
                parsed_name, _, _ = parse_skill_markdown(
                    raw_text, fallback_name=child.name
                )
                if parsed_name.strip().lower() == target_key:
                    matched_dir = child
                    break
            except OSError:
                continue

    if matched_dir is None:
        raise KeyError(f"Global skill {name!r} not found in {resolved_root}.")

    if matched_dir.parent.resolve() != resolved_root:
        raise ValueError(f"Refusing to delete path outside {resolved_root}.")

    shutil.rmtree(matched_dir)
    return matched_dir
