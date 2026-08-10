"""Offline tests for the ns-context-injector plugin.

Run with the Hermes venv python and the repo on sys.path:
    cd ~/projects/ns-context-injector
    ~/.hermes/hermes-agent/venv/bin/python -m pytest tests/test_plugin.py -v
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

REPO = Path.home() / ".hermes" / "hermes-agent"
sys.path.insert(0, str(REPO))
PLUGIN_DIR = Path(__file__).resolve().parent.parent


def load_plugin():
    spec = importlib.util.spec_from_file_location(
        "ns_context_injector", PLUGIN_DIR / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def profile_tree(tmp_path, monkeypatch):
    """Temp hermes home with two profiles, each with AGENTS.md + config."""
    home = tmp_path / "hermes"
    profiles_root = home / "profiles"

    for name, role, extra in (
        ("alpha", "Alpha role body", "Alpha company body"),
        ("beta", "Beta role body", "Beta company body"),
    ):
        phome = profiles_root / name
        phome.mkdir(parents=True)
        (phome / "AGENTS.md").write_text(role, encoding="utf-8")
        company = tmp_path / f"COMPANY-{name}.md"
        company.write_text(extra, encoding="utf-8")
        (phome / "config.yaml").write_text(
            "context:\n  additional_files:\n    - %s\n" % company,
            encoding="utf-8",
        )

    default_home = home  # default profile == home root
    (default_home / "plugins").mkdir(parents=True, exist_ok=True)

    import hermes_cli.profiles as profiles_mod

    monkeypatch.setattr(profiles_mod, "_get_profiles_root", lambda: profiles_root)
    monkeypatch.setattr(profiles_mod, "_get_default_hermes_home", lambda: default_home)
    return {"home": home, "profiles_root": profiles_root}


def test_register_wraps_and_guards(monkeypatch):
    plugin = load_plugin()
    import agent.system_prompt as sp

    sentinel = lambda agent, system_message=None: {"stable": "", "context": "", "volatile": ""}
    monkeypatch.setattr(sp, "build_system_prompt_parts", sentinel)

    class Ctx:
        profile_name = "test"

    plugin.register(Ctx())
    wrapped = sp.build_system_prompt_parts
    assert wrapped is not sentinel
    assert getattr(wrapped, "_ns_context_injector", False)

    # Second register with an already-wrapped function must not double-wrap.
    plugin._PATCHED = False
    plugin.register(Ctx())
    assert sp.build_system_prompt_parts is wrapped


def test_profile_aware_injection(profile_tree, monkeypatch):
    plugin = load_plugin()
    import agent.system_prompt as sp

    def fake_original(agent, system_message=None):
        return {"stable": "S", "context": "ORIGINAL-CONTEXT", "volatile": "V"}

    monkeypatch.setattr(sp, "build_system_prompt_parts", fake_original)

    class Ctx:
        profile_name = "test"

    plugin.register(Ctx())

    os.environ["HERMES_SESSION_PROFILE"] = "alpha"
    try:
        parts = sp.build_system_prompt_parts(object())
    finally:
        os.environ.pop("HERMES_SESSION_PROFILE", None)

    ctx = parts["context"]
    assert "ORIGINAL-CONTEXT" in ctx  # original content preserved
    assert "Alpha role body" in ctx  # profile AGENTS.md injected
    assert "Alpha company body" in ctx  # additional_files injected
    assert "Beta role body" not in ctx  # no cross-profile leakage


def test_profile_isolation(profile_tree, monkeypatch):
    plugin = load_plugin()
    import agent.system_prompt as sp

    monkeypatch.setattr(
        sp,
        "build_system_prompt_parts",
        lambda agent, system_message=None: {"stable": "", "context": "", "volatile": ""},
    )

    class Ctx:
        profile_name = "test"

    plugin.register(Ctx())

    os.environ["HERMES_SESSION_PROFILE"] = "beta"
    try:
        parts = sp.build_system_prompt_parts(object())
    finally:
        os.environ.pop("HERMES_SESSION_PROFILE", None)

    ctx = parts["context"]
    assert "Beta role body" in ctx
    assert "Beta company body" in ctx
    assert "Alpha role body" not in ctx


def test_missing_config_and_missing_file(profile_tree, monkeypatch):
    plugin = load_plugin()
    phome = profile_tree["profiles_root"] / "alpha"
    # Break the configured path; AGENTS.md should still load.
    (phome / "config.yaml").write_text(
        "context:\n  additional_files:\n    - /nonexistent/NOPE.md\n",
        encoding="utf-8",
    )
    sections = plugin._collect_sections(phome)
    joined = "\n".join(sections)
    assert "Alpha role body" in joined
    assert "NOPE" not in joined

    # Profile with no config.yaml at all: still loads AGENTS.md, no crash.
    (phome / "config.yaml").unlink()
    sections = plugin._collect_sections(phome)
    assert any("Alpha role body" in s for s in sections)


def test_wrapper_never_breaks_original(profile_tree, monkeypatch):
    plugin = load_plugin()
    import agent.system_prompt as sp

    monkeypatch.setattr(
        sp,
        "build_system_prompt_parts",
        lambda agent, system_message=None: {"stable": "", "context": "BASE", "volatile": ""},
    )

    class Ctx:
        profile_name = "test"

    plugin.register(Ctx())

    # Force _session_profile_home to explode — wrapper must swallow it.
    monkeypatch.setattr(
        plugin, "_session_profile_home", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    parts = sp.build_system_prompt_parts(object())
    assert parts["context"] == "BASE"
