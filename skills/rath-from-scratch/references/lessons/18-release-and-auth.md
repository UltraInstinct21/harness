# Lesson 18 — Installation and First-Run Setup

- **Unit:** VI. Concurrency and Release
- **Driving question:** Which key will the installed CLI use?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-17-release`
- **Reference code (reveal only after attempt):** `src/rath_cli/auth.py`, `pyproject.toml`, `docs/dev-notes-15.md`

## Learning Objectives
- Package a Python agent harness with clean CLI entrypoints (`pyproject.toml` `[project.scripts]`) and **zero baked-in development settings or `.env` assumptions**.
- Separate **shareable preferences** (`config.toml`) from **private credentials** (`auth.json` with POSIX `0600` permissions + atomic write).
- Implement **environment-first credential precedence** (`env var > saved auth.json > none`) so CI overrides never overwrite a user's saved local key.

## Prerequisites
- Lesson 13 (layered config) & Lesson 17 (full harness complete).

## 1. Opening Problem & Prediction (Ask, Then Wait)
Your teammate installs your harness globally (`uv tool install my-harness`) and runs it in a brand-new project with no `.env` file.
1. They connect OpenAI via `/connect`, saving `KEY_SAVED` on disk, and pick a default model via `/model`.
2. Later, a CI job (or one-off shell command) runs with `OPENAI_API_KEY=KEY_ENV`.
3. After the CI job finishes, they open a normal shell with no `OPENAI_API_KEY` set.

**Ask and wait:**
> "Three quick predictions: (1) Why shouldn't `/connect` save `KEY_SAVED` inside `config.toml` alongside the default model? (2) During the CI job with `OPENAI_API_KEY=KEY_ENV`, which key wins? (3) In the next normal shell without the env var, which key is used?"

## 2. Offline Experiment
Have the learner inspect (or simulate in Python using fake placeholder strings like `"sk-test-env-1234"` and `"sk-test-saved-9999"` — never real secrets!):
- Check POSIX permissions via `stat.S_IMODE(path.stat().st_mode) == 0o600`.
- Mask secrets for UI display (`mask_secret("sk-test-saved-9999") -> "sk-t...9999"`), ensuring short secrets don't accidentally reveal themselves!

## 3. Core Concept & Tradeoff
- **Mental model:**
  - **Settings vs Secrets split:** Ordinary preferences live in `~/.config/<app>/config.toml` (safe to version in dotfiles). Secrets live in `~/.config/<app>/auth.json`, written atomically with `0o600` permissions (owner read/write only).
  - **Env-first resolution:** `resolve_api_key(provider, env, auth_store)`:
    1. If `env.get(provider_env_var, "").strip()` is non-empty -> return `(value, source="env")` immediately!
    2. Else check `auth_store.get(provider)` -> return `(value, source="auth_file")`.
    3. Else return `(None, source="missing")`.
  - **Packaging hygiene:** Declare `[project.scripts]` entrypoints in `pyproject.toml`, ensure the wheel builds cleanly (`uv build`), and verify zero runtime dependency on `.env` or repo-relative paths.
- **Tradeoff:** Env-first precedence makes CI and temporary overrides painless, **but** updating a saved key via `/connect` appears to "do nothing" if a stale `OPENAI_API_KEY` is still exported in the shell — so always display the **credential source** (`env` vs `auth.json`) in status/diagnostics!

## 4. Scoped Implementation Exercise
Ask the learner to build `auth.py` with:
1. `AuthStore(path: Path)`: `set_key(provider, value)` writes atomically via temp file in the same directory with `0o600` permissions (`os.chmod(tmp, 0o600)` before/after write, then `os.replace`); `get_key(provider)` reads back cleanly; `remove_key(provider)` deletes it.
2. `mask_secret(secret: str) -> str`: never returns the full secret even for short strings!
3. `resolve_api_key(provider, env, store) -> tuple[str | None, str]`: returns `(key, source)` with env taking precedence over `store` without mutating `store`.
4. Finalize the `[project.scripts]` entrypoint (`my-harness = "my_harness.cli.app:main"`) in the `pyproject.toml` started in Lesson 00 (see [references/project-layout.md](../project-layout.md)), run `uv build` (or `python -m build`), and verify a clean install (`uv tool install .` or `pip install dist/*.whl` in a fresh venv) runs `my-harness` from outside the repo.

**Acceptance check (`pytest`):**
- Saved `auth.json` has exact `0o600` mode on POSIX.
- Env override beats saved key, returns `source="env"`, and does NOT overwrite `auth.json`.
- Unsetting the env var falls back cleanly to `source="auth_file"`.
- Whitespace-only env var (`OPENAI_API_KEY="   "`) is treated as empty and falls back to `auth.json`.
- `mask_secret("abcd")` does NOT return `"abcd"`.

**Graduated Hints:**
- *L1:* "What if `os.chmod` happens *after* writing a world-readable file? How do you avoid that brief race window?"
- *L2:* "Open the temp file with `os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)` so it is born private, write JSON, close, and `os.replace(tmp_path, target)`."
- *L3:* Outline `resolve_api_key` checking `from_env = env.get(env_var, "").strip()`, returning early if non-empty, else consulting `store.get_key(provider)`.

## 5. Deliberate Stress Test
1. Pass `env={"OPENAI_API_KEY": "   "}` (whitespace only!) alongside a valid saved key — verify it doesn't send `"   "` as an Authorization header!
2. Pass a 4-character secret `"1234"` to `mask_secret` — verify it returns `"****"` rather than leaking `"1234"`.

## 6. Common Misconceptions
- **"Putting `API_KEY` in `config.toml` is convenient and harmless."** People routinely sync `~/.config/` to public dotfile repos — separate secrets from settings always!
- **"Resolving an env var should cache it into `auth.json`."** Never! A temporary CI or shell override must leave persistent user credentials untouched.

## 7. Teach-Back Check & Course Capstone
**Teach-back (wait for answer):**
> "You updated your saved key via `/connect`, yet your CLI keeps hitting the old account. What is the first thing you check, and how does showing the credential `source` make this obvious?"

**Course Wrap-Up & Capstone:**
Congratulate the learner on completing all 18 lessons! Ask them to trace **one end-to-end prompt** ("Fix `add(2, 3)`") from the installed CLI command through config/auth resolution, context building, provider streaming + SSE framing, tool accumulation, hooks + permission policy, parallel safe reads, session persistence, and back to the user — then offer the Capstone Challenge from `references/curriculum.md`!
