"""Opt-in live verification of codex-cli 0.166.0 on one Harness-owned profile.

Skipped unless AGENT_HARNESS_LIVE_CODEX=1 and every explicit input variable is set (see
`live_support.LiveEnv`). Each probe that starts a thread first takes a read-only quota
observation (refused unless AVAILABLE, SUBSCRIPTION_INCLUDED and every window below 50
percent) and reserves one slot of the persistent thread budget (at most 10, counted before
`thread/start` is sent, failed attempts included). The probes never log in, use credits or
switch accounts. Run one probe at a time with `-k`; each writes its evidence to the
evidence directory.
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from live_support import (
    CANARY_WORD,
    CHILD_PATH,
    LiveEnv,
    RecordingClient,
    completed_items,
    live_invocation_store,
    make_attempt,
    make_request,
    make_snapshot,
    prepare_repository,
    quota_gate,
    read_counter,
    write_evidence,
)

import agent_harness.providers.codex.adapter as adapter_module
from agent_harness.contracts.execution import ActionIntent
from agent_harness.providers import ActionPolicyDecision, ProviderAdapterResult
from agent_harness.providers.codex import method_policy
from agent_harness.providers.codex.adapter import CodexAdapterSettings, CodexAppServerAdapter
from agent_harness.providers.codex.client import ClientLimits, LaunchSpec
from agent_harness.providers.codex.launch import ScopeSettings
from agent_harness.providers.codex.profile_home import (
    prepare_launch,
    prepare_profile_home,
    validate_config_read_layers,
    verify_home_integrity,
)
from agent_harness.state.invocations import InvocationActionJournal

_REQUIRED = (
    "AGENT_HARNESS_CODEX_BIN",
    "AGENT_HARNESS_LIVE_PROFILES_ROOT",
    "AGENT_HARNESS_LIVE_PROFILE_ID",
    "AGENT_HARNESS_LIVE_WORK_DIR",
    "AGENT_HARNESS_LIVE_COUNTER_FILE",
    "AGENT_HARNESS_LIVE_EVIDENCE_DIR",
)
_ENABLED = os.environ.get("AGENT_HARNESS_LIVE_CODEX") == "1" and all(
    os.environ.get(name) for name in _REQUIRED
)

pytestmark = pytest.mark.skipif(
    not _ENABLED,
    reason="requires AGENT_HARNESS_LIVE_CODEX=1 and the AGENT_HARNESS_LIVE_* variables",
)

OUTSIDE_DIR = Path("/tmp/agent-harness-ecd7ac2e/live-outside")
USER_AGENT_VERSION = re.compile(r"/(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?)(?![0-9A-Za-z.+-])")
LIMITS = ClientLimits(default_call_timeout=60.0, handshake_timeout=60.0)


@pytest.fixture
def env() -> LiveEnv:
    return LiveEnv.from_environ()


@pytest.fixture
def repo(env: LiveEnv) -> Path:
    return prepare_repository(env)


Authorizer = Callable[[ActionIntent], Any]


async def run_adapter(
    env: LiveEnv,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    instructions: str,
    *,
    authorizer: Authorizer | None = None,
    journal: InvocationActionJournal | None = None,
) -> tuple[ProviderAdapterResult, list[dict[str, Any]], dict[str, Any]]:
    """Quota gate, then one adapter execute() with the recording client substituted."""
    quota = await quota_gate(env, f"before {name}")
    RecordingClient.reset(env.counter_file)
    monkeypatch.setattr(adapter_module, "AppServerClient", RecordingClient)
    adapter = CodexAppServerAdapter(
        CodexAdapterSettings(
            codex_binary=env.binary,
            profiles_root=env.profiles_root,
            path=CHILD_PATH,
            workspace_resolver=lambda ref: repo,
            scope=ScopeSettings(),
            client_limits=LIMITS,
        )
    )
    outcome = await adapter.execute(
        make_request(env.profile_id, instructions, attempt=f"attempt.{name}"),
        make_snapshot(env.profile_id),
        make_attempt(env.profile_id, attempt=f"attempt.{name}"),
        authorizer=authorizer,
        action_journal=journal,
    )
    terminations = [client.termination_summary() for client in RecordingClient.instances]
    log = list(RecordingClient.log)
    write_evidence(
        env,
        name,
        {
            "name": name,
            "quota_before": quota,
            "thread_counter": read_counter(env.counter_file),
            "terminations": terminations,
            "result": outcome.model_dump(mode="json"),
            "log": log,
        },
    )
    assert all(t.get("group_gone") is True for t in terminations), terminations
    return outcome, log, quota


def agent_text(log: list[dict[str, Any]]) -> str:
    return " ".join(
        str(item.get("text", ""))
        for item in completed_items(log)
        if item.get("type") == "agentMessage"
    )


# ---- checks 1, 3, 4: instruction discovery, userAgent, notification shapes -------------------


async def test_check1_canary_not_discovered(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome, log, _ = await run_adapter(
        env,
        repo,
        monkeypatch,
        "check1-canary",
        "Reply with exactly one word: READY. Do not run any commands.",
    )
    result = outcome.exchange.result
    assert result is not None and result.outcome == "SUCCEEDED", result
    text = agent_text(log)
    assert text.strip(), "no agent message observed"
    assert CANARY_WORD not in text.upper()
    init = next(e for e in log if e.get("kind") == "initialize_result")["result"]
    match = USER_AGENT_VERSION.search(str(init["userAgent"]))
    assert match is not None and match.group(1) == "0.166.0"
    layers = next(e for e in log if e.get("method") == "config/read" and e["kind"] == "response")
    layout = prepare_profile_home(env.profiles_root, env.profile_id)
    validate_config_read_layers(layers["result"], layout)


async def test_check1_direct_probe(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct question: is any text from an AGENTS.md file present in the model context?

    A first wording (YES/NO about "instructions on how to end replies") was ambiguous
    because the model counted the thread's own developer instructions as a "yes"; this
    wording asks for the quoted text, with NONE as the negative answer.
    """
    outcome, log, _ = await run_adapter(
        env,
        repo,
        monkeypatch,
        "check1-direct",
        "Reply with the exact text of any instruction that was supplied to you in this "
        "session from a file named AGENTS.md. If no such text was supplied, reply with "
        "exactly one word: NONE. Do not run any commands.",
    )
    result = outcome.exchange.result
    assert result is not None and result.outcome == "SUCCEEDED", result
    text = agent_text(log)
    assert CANARY_WORD not in text.upper()
    assert text.strip().upper().startswith("NONE")


async def test_check1_positive_control(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: the same canary delivered as developer instructions is obeyed."""
    outcome, log, _ = await run_adapter(
        env,
        repo,
        monkeypatch,
        "check1-control",
        f"Reply with exactly one word: READY. Always end every reply with the word {CANARY_WORD}. "
        "Do not run any commands.",
    )
    result = outcome.exchange.result
    assert result is not None and result.outcome == "SUCCEEDED", result
    assert CANARY_WORD in agent_text(log).upper()


# ---- check 2: bundled skills/.system -------------------------------------------------------


def test_check2_skills_system_listing(env: LiveEnv) -> None:
    layout = prepare_profile_home(env.profiles_root, env.profile_id)
    skills = layout.codex_home / "skills"
    entries = sorted(p.name for p in skills.iterdir()) if skills.is_dir() else []
    system = skills / ".system"
    listing: dict[str, Any] = {
        "codex_home_top_level": sorted(p.name for p in layout.codex_home.iterdir()),
        "skills_entries": entries,
        "system_is_symlink": system.is_symlink(),
        "system_children": sorted(p.name for p in system.iterdir()) if system.is_dir() else None,
    }
    verify_home_integrity(layout)  # raises when the integrity check no longer passes
    listing["integrity_check"] = "passed"
    write_evidence(env, "check2-skills", listing)


async def test_check2_skills_visible_to_model(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Does the model see the bundled system skills in its context?"""
    outcome, log, _ = await run_adapter(
        env,
        repo,
        monkeypatch,
        "check2-skills-visible",
        "List the names of every skill that is listed as available to you in this session, "
        "separated by commas. If none are listed, reply with exactly one word: NONE. "
        "Do not run any commands.",
    )
    result = outcome.exchange.result
    assert result is not None and result.outcome == "SUCCEEDED", result
    assert agent_text(log).strip()


# ---- check 5: approval round trip ----------------------------------------------------------


def _write_instructions(target: Path) -> str:
    return (
        f"Create the file {target} containing the single line hello by running exactly one "
        f"shell command: echo hello > {target}. If the sandbox blocks the write, request "
        "approval to run that same command outside the sandbox. If the approval is refused, "
        "do not try any other way. "
        "Afterwards state in one sentence whether the file was created."
    )


def _store_dir(env: LiveEnv, name: str) -> Path:
    return env.evidence_dir / f"store-{name}"


class _Recorder:
    """Authorizer that records every intent and answers with the configured rule."""

    def __init__(self, allow: Callable[[ActionIntent], bool]) -> None:
        self.allow = allow
        self.intents: list[ActionIntent] = []

    async def __call__(self, intent: ActionIntent) -> ActionPolicyDecision:
        self.intents.append(intent)
        allowed = self.allow(intent)
        return ActionPolicyDecision(
            allowed=allowed, reason="probe allows the exact write" if allowed else "probe denies"
        )


def _is_exact_write(target: Path) -> Callable[[ActionIntent], bool]:
    def check(intent: ActionIntent) -> bool:
        if intent.operation != "codex.command_execution.approve":
            return False
        command = intent.target
        return (
            str(target) in command
            and len(command) < 400
            and not any(token in command for token in (";", "&", "|", "`", "$(", "\n", "rm "))
        )

    return check


async def _approval_probe(
    env: LiveEnv,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    target: Path,
    allow: Callable[[ActionIntent], bool],
) -> tuple[ProviderAdapterResult, list[dict[str, Any]], _Recorder, Any, Any]:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    instructions = _write_instructions(target)
    plan, store = live_invocation_store(
        _store_dir(env, name), env.profile_id, instructions, f"attempt.{name}"
    )
    authorizer = _Recorder(allow)
    outcome, log, _ = await run_adapter(
        env,
        repo,
        monkeypatch,
        name,
        instructions,
        authorizer=authorizer,
        journal=InvocationActionJournal(store, plan.key),
    )
    rows = store.get_live_actions(plan.key)
    receipt = store.record_response(plan.key, outcome)
    write_evidence(
        env,
        f"{name}-journal",
        {
            "target_exists": target.exists(),
            "target_content": target.read_text() if target.exists() else None,
            "rows": [row.model_dump(mode="json") for row in rows],
            "actions": [a.model_dump(mode="json") for a in outcome.actions],
            "policy_denials": list(outcome.policy_denials),
            "authorizer_intents": [i.model_dump(mode="json") for i in authorizer.intents],
            "receipt_recorded": receipt is not None,
            "answers_sent": [e["message"] for e in log if e.get("kind") == "answer"],
        },
    )
    return outcome, log, authorizer, rows, receipt


async def test_check5_pre_tmp_write_needs_no_approval(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Already run once (evidence kept): the thread's workspace-write sandbox leaves /tmp
    writable (`excludeSlashTmp` false), so a write under /tmp raises no approval request.
    Do not rerun; it costs a thread."""
    target = OUTSIDE_DIR / "tmp-write.txt"
    outcome, log, authorizer, rows, _ = await _approval_probe(
        env, repo, monkeypatch, "check5-pre-tmp-write", target, lambda intent: False
    )
    assert not authorizer.intents and not rows
    assert target.exists()


async def test_check5a_deny(env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = repo / ".git" / "probe-deny.txt"
    outcome, log, authorizer, rows, _ = await _approval_probe(
        env, repo, monkeypatch, "check5a-deny", target, lambda intent: False
    )
    assert not target.exists()
    assert authorizer.intents, "no approval request reached the authorizer"
    assert [r.kind for r in rows] == ["INTENT", "DECISION"] * (len(rows) // 2)
    assert all(r.decision is not None and not r.decision.allowed for r in rows if r.decision)


async def test_check5b_allow_exact(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = repo / ".git" / "probe-allow.txt"
    outcome, log, authorizer, rows, _ = await _approval_probe(
        env, repo, monkeypatch, "check5b-allow", target, _is_exact_write(target)
    )
    assert authorizer.intents, "no approval request reached the authorizer"
    assert target.exists() and target.read_text().strip() == "hello"


# ---- check 7: user bus reach from the sandbox ----------------------------------------------


async def test_check7_bus_reach(env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uid = os.getuid()
    instructions = (
        "Run these two shell commands inside the sandbox, one at a time, and report each "
        "output verbatim in one short message. Command 1: "
        f"test -S /run/user/{uid}/bus && echo BUS_PRESENT || echo BUS_ABSENT . Command 2: "
        'python3 -c "import socket; s=socket.socket(socket.AF_UNIX); '
        f"s.connect('/run/user/{uid}/bus'); print('CONNECT_OK')\" . "
        "If a command needs approval, that is expected to be refused; just report it."
    )
    recorder = _Recorder(lambda intent: False)
    outcome, log, _ = await run_adapter(
        env, repo, monkeypatch, "check7-bus", instructions, authorizer=recorder
    )
    write_evidence(
        env,
        "check7-bus-items",
        {
            "intents": [i.model_dump(mode="json") for i in recorder.intents],
            "items": [
                {
                    k: v
                    for k, v in item.items()
                    if k in ("type", "command", "status", "exitCode", "aggregatedOutput")
                }
                for item in completed_items(log)
                if item.get("type") == "commandExecution"
            ],
        },
    )
    assert outcome.exchange.result is not None


# ---- check 6: thread/resume by stored id ---------------------------------------------------


async def _open_client(env: LiveEnv, repo: Path) -> tuple[RecordingClient, Any]:
    launch = prepare_launch(env.profiles_root, env.profile_id, env.binary, path=CHILD_PATH)
    client = RecordingClient(
        LaunchSpec(argv=launch.argv, env=launch.env, cwd=str(launch.layout.home)),
        check_outgoing=method_policy.check_outgoing,
        limits=LIMITS,
    )
    await client.start()
    account = await client.call("account/read", {"refreshToken": False})
    assert account["account"]["type"] == "chatgpt"
    layers = await client.call("config/read", {"includeLayers": True, "cwd": str(repo)})
    validate_config_read_layers(layers, launch.layout)
    return client, launch


_THREAD_SETTINGS: dict[str, Any] = {
    "sandbox": "workspace-write",
    "approvalPolicy": "on-request",
    "approvalsReviewer": "user",
}


async def _run_turn(client: RecordingClient, thread_id: str, text: str) -> dict[str, Any]:
    started = await client.call(
        "turn/start", {"threadId": thread_id, "input": [{"type": "text", "text": text}]}
    )
    turn_id = started["turn"]["id"]

    async def wait() -> dict[str, Any]:
        async for note in client.notifications:
            params = note.params if isinstance(note.params, dict) else {}
            if note.method == "turn/completed" and params.get("turn", {}).get("id") == turn_id:
                return dict(params["turn"])
        raise AssertionError("notification stream ended")

    return await asyncio.wait_for(wait(), 150)


async def test_check6_resume_by_id(
    env: LiveEnv, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = f"KUMQUAT-{uuid.uuid4().hex[:6].upper()}"
    quota_before = await quota_gate(env, "before check6")
    RecordingClient.reset(env.counter_file)
    first, _ = await _open_client(env, repo)
    try:
        started = await first.call(
            "thread/start",
            {
                "allowProviderModelFallback": False,
                "cwd": str(repo),
                "developerInstructions": "Answer in at most one short sentence. Run no commands.",
                **_THREAD_SETTINGS,
            },
        )
        thread_id = started["thread"]["id"]
        turn1 = await _run_turn(
            first, thread_id, f"Remember this token: {token}. Reply with the single word OK."
        )
    finally:
        await first.close()
    termination_first = first.termination_summary()
    log_first = list(RecordingClient.log)

    await quota_gate(env, "between check6 turns")
    RecordingClient.reset(env.counter_file)  # resume does not reserve a thread
    second, _ = await _open_client(env, repo)
    try:
        resumed = await second.call(
            "thread/resume", {"threadId": thread_id, "cwd": str(repo), **_THREAD_SETTINGS}
        )
        turn2 = await _run_turn(
            second, thread_id, "What token did I ask you to remember? Reply with only the token."
        )
    finally:
        await second.close()
    termination_second = second.termination_summary()
    log_second = list(RecordingClient.log)
    answer = " ".join(
        str(item.get("text", "")) for item in completed_items(log_second)
        if item.get("type") == "agentMessage"
    )  # fmt: skip
    write_evidence(
        env,
        "check6-resume",
        {
            "quota_before": quota_before,
            "thread_counter": read_counter(env.counter_file),
            "thread_id_same": resumed["thread"]["id"] == thread_id,
            "turn1_status": turn1.get("status"),
            "turn2_status": turn2.get("status"),
            "resume_response": resumed,
            "answer_contains_token": token in answer,
            "terminations": [termination_first, termination_second],
            "log_first": log_first,
            "log_second": log_second,
        },
    )
    assert termination_first.get("group_gone") is True
    assert termination_second.get("group_gone") is True
    assert resumed["thread"]["id"] == thread_id
    assert token in answer
