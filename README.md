# ns-context-injector

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that
injects per-profile and organization-level context files into every session's
system prompt at prompt-build time — no tool calls, no agent action, no
runtime dependency after injection.

## The problem it solves

Stock Hermes auto-loads exactly one profile-level file (`SOUL.md` — the
agent's persona). Everything else is discovered from the current working
directory upward, first-match-wins. That model breaks down when you run a
fleet of role-specialized profiles behind a multiplex gateway:

- A profile's operational contract — role scope, safety constraints,
  delegation policy, escalation routes (conventionally `AGENTS.md` in the
  profile home) — is invisible to the model unless the session happens to
  start in the right directory.
- Organization-wide context that should reach *every* agent — a charter,
  team conventions, legal posture, living SOP documents that describe
  standing procedures outside any single agent's contract — has no
  supported injection point at all.

The demonstrated cost of this gap: an agent acting out of role for an hour
because the document that prohibits it was never loaded.

## What it injects

At session start (and on prompt rebuild after context compression):

1. `<profile_home>/AGENTS.md` — auto-detected; the profile's operational
   contract.
2. Every file listed under `context.additional_files` in that profile's
   `config.yaml` — organization charter, SOPs, any living document.

Content is appended to the prompt's session-stable band, so in-session
prompt-cache stability is preserved. These are *living documents*: edit the
file once, every agent loads the new version at its next session. Nothing is
frozen into per-agent prompt text.

## Design rules

- **Additive-only wrapper.** Calls the original prompt builder, then appends.
  Never modifies, reorders, or deduplicates existing prompt content.
- **Fail-open.** Any error logs a warning and leaves the original prompt
  untouched. Missing files are skipped, not fatal.
- **Multiplex-gateway safe.** Resolves the *session* profile
  (`HERMES_SESSION_PROFILE` contextvar, stamped per inbound message), not the
  gateway's launch profile. Falls back to `$HERMES_HOME` for CLI/cron.
- **Profile-isolated.** Each profile reads only its own `AGENTS.md` and its
  own `additional_files` list.

## Deploy

```bash
# 1. Install into the plugin directory of the profile that runs the gateway
#    (symlink = single source of truth for updates)
ln -s /path/to/ns-context-injector "$HERMES_HOME/plugins/ns-context-injector"

# 2. Enable (writes plugins.enabled in the profile's config.yaml)
hermes plugins enable ns-context-injector

# 3. Per profile: list organization-level documents in that profile's
#    config.yaml (AGENTS.md needs no config — auto-detected in profile home):
#
#    context:
#      additional_files:
#        - /path/to/org/CHARTER.md
#        - /path/to/org/sops/incident-response.md
#
#    Use `hermes config set` — do not hand-edit config.yaml.

# 4. Restart the gateway. Plugin discovery runs at startup only.
#    NOTE: this affects all profiles served by that gateway.
```

Verify after restart: grep the gateway log for `ns-context-injector: active`.

## Rollback

```bash
hermes plugins disable ns-context-injector
rm "$HERMES_HOME/plugins/ns-context-injector"
# restart gateway
```

## Test

```bash
cd /path/to/ns-context-injector
python3 -m pytest tests/ -v
```

Covers: wrapper application + double-wrap guard, profile-aware injection,
cross-profile isolation, missing config/file tolerance, fail-open on
resolver errors.

## Interaction with Hermes updates

The wrapper depends on one upstream symbol:
`agent.system_prompt.build_system_prompt_parts(agent, system_message=None)`.
If upstream renames or re-signatures it, the plugin logs a warning at startup
and stays inactive — it will never silently corrupt a prompt. After each
Hermes update, check the log line above.

If upstream ever adds native support for profile-level context files (e.g. a
`context.additional_files` key in core), delete this plugin.

## License

MIT (see LICENSE).
