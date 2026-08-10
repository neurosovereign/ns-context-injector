"""NeuroSovereign context injector for Hermes.

Wraps ``agent.system_prompt.build_system_prompt_parts`` (additive wrapper:
calls the original, then appends) so that every session's system prompt
includes, for the *session's* Hermes profile:

1. ``<profile_home>/AGENTS.md`` — role definition, delegation policy, safety
   constraints (authored by the agent pipeline, stored per profile).
2. Every file listed under ``context.additional_files`` in that profile's
   ``config.yaml`` — e.g. the company-wide living document ``COMPANY.md``.

Both are read fresh at prompt-build time (session start, and on rebuild after
context compression) and appended to the ``context`` tier of the prompt —
the session-stable band — so prompt-cache stability within a session is
preserved.

Profile resolution (multiplex-gateway safe):
  1. ``HERMES_SESSION_PROFILE`` session contextvar (stamped per inbound
     gateway message; propagates into the agent worker via copy_context).
  2. ``get_hermes_home()`` fallback (CLI / cron / single-profile surfaces).

Failure policy: any error logs a warning and leaves the original prompt
untouched. The wrapper never breaks prompt assembly.

Deploy: symlink or copy this directory into the gateway launch profile's
``~/.hermes/plugins/`` and add ``ns-context-injector`` to ``plugins.enabled``
in that profile's config.yaml. Plugin discovery runs at gateway startup, so a
gateway restart is required.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List, Optional

LOG = logging.getLogger(__name__)

_PATCHED = False


# ---------------------------------------------------------------------------
# Profile resolution
# ---------------------------------------------------------------------------

def _session_profile_home() -> Optional[Path]:
    """Resolve the profile home for the *current session*, multiplex-safe."""
    name = ""
    try:
        from gateway.session_context import get_session_env

        name = (get_session_env("HERMES_SESSION_PROFILE") or "").strip()
    except Exception:
        name = ""

    if name:
        try:
            from hermes_cli.profiles import _get_default_hermes_home, _get_profiles_root

            if name == "default":
                return _get_default_hermes_home()
            home = _get_profiles_root() / name
            return home if home.is_dir() else None
        except Exception:
            return None

    # CLI / cron / unscoped fallback: the active HERMES_HOME.
    try:
        from hermes_constants import get_hermes_home

        return get_hermes_home()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Config + content loading
# ---------------------------------------------------------------------------

def _additional_files(profile_home: Path) -> List[str]:
    """Read ``context.additional_files`` from a profile's config.yaml.

    Reads the file directly (not ``load_config()``) so the *session* profile's
    config is used even when another profile is process-active — mirrors the
    ``_profile_configured_cwd`` pattern in ``tui_gateway/server.py``.
    """
    try:
        from hermes_cli.config import _expand_env_vars, read_user_config_raw

        cfg_path = profile_home / "config.yaml"
        if not cfg_path.exists():
            return []
        data: Any = read_user_config_raw(cfg_path)
        expanded = _expand_env_vars(data)
        if isinstance(expanded, dict):
            data = expanded
        if not isinstance(data, dict):
            return []
        context_cfg = data.get("context")
        if not isinstance(context_cfg, dict):
            return []
        files = context_cfg.get("additional_files")
        if not isinstance(files, list):
            return []
        return [str(f) for f in files if str(f).strip()]
    except Exception as exc:
        LOG.warning("ns-context-injector: could not read %s config: %s", profile_home, exc)
        return []


def _load_section(path: Path, label: str) -> Optional[str]:
    """Read, prompt-injection-scan, and size-cap one context file."""
    from agent.prompt_builder import _scan_context_content, _truncate_content

    try:
        content = path.read_text(encoding="utf-8").strip()
    except Exception as exc:
        LOG.warning("ns-context-injector: could not read %s: %s", path, exc)
        return None
    if not content:
        return None
    content = _scan_context_content(content, label)
    return _truncate_content(
        f"## {label}\n\n{content}", label, read_path=str(path)
    )


def _collect_sections(profile_home: Path) -> List[str]:
    sections: List[str] = []

    agents_md = profile_home / "AGENTS.md"
    if agents_md.exists():
        section = _load_section(agents_md, "AGENTS.md")
        if section:
            sections.append(section)

    for entry in _additional_files(profile_home):
        p = Path(entry).expanduser()
        if not p.is_absolute():
            p = profile_home / p
        if not p.exists():
            LOG.warning("ns-context-injector: configured file missing: %s", p)
            continue
        section = _load_section(p, p.name)
        if section:
            sections.append(section)

    return sections


# ---------------------------------------------------------------------------
# Prompt-assembly wrapper
# ---------------------------------------------------------------------------

def _make_wrapper(original):
    def wrapped(agent, system_message=None, *args, **kwargs):
        parts = original(agent, system_message, *args, **kwargs)
        try:
            home = _session_profile_home()
            if home is not None:
                sections = _collect_sections(home)
                if sections:
                    block = "# Agent Context\n\n" + "\n\n".join(sections)
                    existing = parts.get("context", "") or ""
                    parts["context"] = (
                        (existing + "\n\n" + block).strip() if existing else block
                    )
        except Exception:
            LOG.warning("ns-context-injector: injection failed", exc_info=True)
        return parts

    wrapped._ns_context_injector = True  # re-wrap guard
    return wrapped


def register(ctx):
    global _PATCHED
    if _PATCHED:
        return

    try:
        import agent.system_prompt as sp
    except Exception as exc:
        LOG.exception("ns-context-injector: could not import agent.system_prompt: %s", exc)
        return

    original = getattr(sp, "build_system_prompt_parts", None)
    if not callable(original):
        LOG.warning("ns-context-injector: build_system_prompt_parts missing; inactive")
        return
    if getattr(original, "_ns_context_injector", False):
        _PATCHED = True
        return

    sp.build_system_prompt_parts = _make_wrapper(original)
    _PATCHED = True
    LOG.info("ns-context-injector: active (profile-aware AGENTS.md + additional_files)")
