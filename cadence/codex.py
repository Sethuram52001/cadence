"""Run Codex with a clean environment and an explicit I/O capability check."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .guardrails import ProviderUnavailable, decode_document


# A requested feature override can be ignored. Check the effective state too.
_DISABLED = (
    "shell_tool", "shell_snapshot", "apps", "plugins", "hooks",
    "browser_use", "browser_use_external", "computer_use", "view_image",
    "image_generation", "memories", "goals", "multi_agent", "multi_agent_v2",
    "js_repl", "code_mode", "web_search_request", "web_search_cached",
    "tool_suggest", "sleep_tool", "remote_plugin", "skill_mcp_dependency_install",
    "code_mode_host", "in_app_local_automation", "browser_use_full_cdp_access",
    "in_app_browser", "tool_call_mcp_elicitation", "workspace_dependencies",
    "plugin_sharing", "mcp_connection_sharing",
)

# Reviewed with CLI 0.177.4 in an empty home. These flags do not grant
# independent I/O in an ephemeral exec with the above capabilities off.
# A new enabled feature needs review before any article content is sent.
_PASSIVE = frozenset("""
    api_key_cyber_access_programs api_key_model_discovery auth_elicitation
    bedrock_setup_wizard browser_annotation_api cli_daybreak code_mode_host_output_truncation
    code_mode_interrupt collaboration_modes command_sessions_world_state compaction_image_budget
    concurrent_reasoning_summaries content_item_kinds daemon_auto_start daemon_updates
    defer_async_user_messaging defer_goal_tools deferred_tool_world_state enable_request_compression
    fast_mode gateway_setup_wizard gcp_setup_wizard guardian_approval
    guardian_include_additional_context guardian_reuse_parent_compaction hide_model_catalog_in_context
    in_app_chat in_app_dictation in_app_updates in_app_voice incremental_tools
    incremental_tools_legacy incremental_tools_legacy_gcp instant_interrupt item_ids
    mcp_lazy_stdio_startup mcp_oauth_refresh_coordination mcp_shared_repl_cwd mentions_v2
    model_catalog_in_context model_catalog_lookup omit_skill_descriptions pets pets_creation
    prediction_preserve_parent_tools realtime_conversation reasoning_effort_override
    resize_all_images retain_client_tool_outputs sqlite steer system_proxy_fallback
    terminal_resize_reflow tool_search_always_defer_mcp_tools tui_app_server tui_workspace
    ultrafast_mode unbounded_connection_retries unified_exec unified_exec_tty unified_image_budget
    untrusted_as_tool_output worktrees write_stdin_approval
""".split())


def _verify_features(output):
    disabled = set()
    for line in output.decode().splitlines():
        fields = line.split()
        if not fields:
            continue
        if len(fields) < 3 or fields[-1] not in {"true", "false"}:
            raise ValueError("Malformed Codex feature list")
        if fields[-1] == "false":
            disabled.add(fields[0])
        elif fields[0] not in _PASSIVE:
            raise ValueError(f"Codex cannot isolate enabled feature {fields[0]}")
    for feature in _DISABLED:
        if feature not in disabled:
            raise ValueError(f"Codex cannot verify disabled {feature}")


@contextmanager
def _session(timeout=lambda seconds: seconds):
    with TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        env = {"HOME": str(home), "CODEX_HOME": str(home), "PATH": os.environ["PATH"]}
        command = ["codex", "--no-daemon", "--ask-for-approval", "never"]
        for feature in _DISABLED:
            command.extend(["--disable", feature])
        command.extend(["-c", 'web_search="disabled"', "-c", "agents.enabled=false"])
        work = Path(tmp) / "work"
        work.mkdir()

        def run(args, payload=b""):
            try:
                result = subprocess.run(command + args, cwd=work, env=env, input=payload,
                                        capture_output=True, timeout=timeout(600 if payload else 10))
            except subprocess.TimeoutExpired:
                if payload:
                    raise ProviderUnavailable("Codex generation timed out") from None
                raise ValueError("Codex timed out") from None
            if result.returncode:
                if payload:
                    raise ProviderUnavailable("Codex generation failed")
                raise ValueError(f"Codex {args[0]} failed")
            return result

        yield home, run


_EXEC_OPTIONS = ["--ephemeral", "--ignore-user-config", "--ignore-rules",
                 "--strict-config", "--sandbox", "read-only", "--skip-git-repo-check"]

# CLI 0.177.4 emits these configuration warnings as error items before the turn.
_STARTUP_WARNINGS = {
    f"`[features].{feature}` is deprecated because web search is enabled by default. "
    '(Set `web_search` to `"live"`, `"indexed"`, `"cached"`, or `"disabled"` at the top level '
    "(or under a profile) in config.toml if you want to override it.)"
    for feature in ("web_search_cached", "web_search_request")
} | {
    "Code Mode is unavailable because code-mode host is disabled. "
    "Code mode will fail closed; enable `features.code_mode_host` and install `codex-code-mode-host`."
}


def output_mode(preference=None):
    """Resolve supported flags before calculating available prompt space."""
    with _session() as (_, run):
        help_text = run(["exec", "--help"]).stdout.decode()
    mode = preference or ("native" if "--output-schema" in help_text else "prompt")
    required = _EXEC_OPTIONS + ["--json", "--output-last-message"]
    if mode == "native":
        required.append("--output-schema")
    for option in required:
        if option not in help_text:
            raise ValueError(f"Codex isolation requires {option}")
    return mode


def generate(provider, request, audit):
    with _session(audit.timeout) as (home, run):
        _verify_features(run(["features", "list"]).stdout)

        # Only the explicitly selected login is visible in the clean Codex home.
        source = os.getenv("CADENCE_CODEX_HOME")
        if not source or not (Path(source) / "auth.json").is_file():
            raise ValueError("Set CADENCE_CODEX_HOME to a dedicated Codex login directory")
        (home / "auth.json").symlink_to(Path(source).resolve() / "auth.json")
        status = run(["login", "status"])
        if b"Logged in using ChatGPT" not in status.stdout + status.stderr:
            raise ValueError("Codex needs an active ChatGPT login")

        if decode_document(run(["mcp", "list", "--json"]).stdout.decode()) != []:
            raise ValueError("Codex isolation requires an empty MCP server list")

        message = home.parent / "final.json"
        args = ["exec", *_EXEC_OPTIONS, "--model", provider["model"],
                "--json", "--output-last-message", str(message)]
        if provider["structured_output"] == "native":
            schema = home.parent / "schema.json"
            schema.write_text(json.dumps(audit.schema), encoding="utf-8")
            args.extend(["--output-schema", str(schema)])
        prompt = audit.check(json.dumps(request, ensure_ascii=False).encode())
        result = run([*args, "-"], prompt)
        _validate_events(result.stdout, audit)
        if not message.is_file() or message.is_symlink():
            raise ValueError("Codex did not return a final message file")
        return message.read_bytes().decode("utf-8")


def _validate_events(stream, audit):
    try:
        events = [decode_document(line.decode()) for line in stream.splitlines()]
        usage = events[-1].get("usage") or {}
        audit.usage(usage.get("input_tokens"), usage.get("output_tokens"))
        for event in events:
            if "model" in event:
                audit.confirm_model(event["model"])
        turn_started = False
        for event in events[:-1]:
            if event["type"] == "thread.started":
                continue
            if event["type"] == "turn.started":
                turn_started = True
                continue
            if (not turn_started and event["type"] == "item.completed"
                    and event["item"]["type"] == "error"
                    and event["item"].get("message") in _STARTUP_WARNINGS):
                continue
            if (event["type"] not in ("item.started", "item.updated", "item.completed")
                    or event["item"]["type"] not in ("agent_message", "reasoning")):
                raise ValueError
        turn = events[-1]
        if turn["type"] != "turn.completed":
            raise ValueError
    except (AttributeError, TypeError, KeyError, ValueError, IndexError):
        raise ValueError("Malformed or incomplete Codex result") from None
