# ns-context-injector

NeuroSovereign-local Hermes plugin. Injects per-profile context into every
session's system prompt at prompt-build time (session start, and rebuild after
compression), without tool calls or agent action:

1. `<profile_home>/AGENTS.md` — role definition, delegation policy, safety
   constraints (pipeline-authored).
2. Files listed under `context.additional_files` in the profile's
   `config.yaml` — e.g. the living company document
   `/home/neurosovereign/brain/COMPANY.md`.

Content lands in the prompt's `context` tier (session-stable band), so
in-session prompt-cache stability is preserved.

## Why a plugin (not a core patch)

Plugin discovery scans `~/.hermes/plugins/` at gateway startup; plugins live
outside the Hermes repo, so `hermes` updates never overwrite them. The wrapper
is additive (call original, append) and fails open: any error logs a warning
and leaves the original prompt untouched.

Profile resolution is multiplex-gateway safe: `HERMES_SESSION_PROFILE`
session contextvar first (stamped per inbound message), `get_hermes_home()`
fallback for CLI/cron.

## Deploy

```bash
# 1. Install into the gateway launch profile's plugin dir (symlink = single source)
ln -s /home/neurosovereign/projects/ns-context-injector ~/.hermes/plugins/ns-context-injector

# 2. Enable (writes plugins.enabled in ~/.hermes/config.yaml)
HOME=/home/neurosovereign hermes plugins enable ns-context-injector

# 3. Per profile: add the company document (and any other living docs)
#    to the profile's config.yaml:
#
#    context:
#      additional_files:
#        - /home/neurosovereign/brain/COMPANY.md
#
#    (AGENTS.md needs no config — it is auto-detected in the profile home.)

# 4. Restart the gateway (plugin discovery runs at startup only).
#    APPROVAL-GATED: affects all profiles.
```

## Rollback

```bash
HOME=/home/neurosovereign hermes plugins disable ns-context-injector
rm ~/.hermes/plugins/ns-context-injector
# restart gateway
```

## Test

```bash
cd ~/projects/ns-context-injector
python3 -m pytest tests/ -v
```

Covers: wrapper application + double-wrap guard, profile-aware injection,
cross-profile isolation, missing config/file tolerance, fail-open on
resolver errors.

## Interaction with Hermes updates

The wrapper depends on one upstream symbol:
`agent.system_prompt.build_system_prompt_parts(agent, system_message=None)`.
If upstream renames or re-signatures it, the plugin logs a warning at gateway
startup and stays inactive (never silent prompt corruption). After each
Hermes update, grep the gateway log for `ns-context-injector: active`.

If upstream ever adds native support for profile-level context files
(e.g. a `context.additional_files` config key in core), delete this plugin.
