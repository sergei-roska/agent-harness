"""Run `operator ... product-runtime-start --live-codex` unchanged with child diagnostics.

Usage: start_diag.py LOG OPERATOR_ARGS...
The live child normally has stderr discarded. This wrapper re-launches it with the same argv
through a small bootstrap that appends content-free diagnostics to LOG: guard verdicts with the
rate-limit shape, turn interrupts, command-input snapshot failures, owner-loop turns and
uncertainty, protocol violations and the head of an oversize app-server line, plus every thread's
Python stack on `kill -USR1 <owner pid>`. It never logs account data, environment or credentials.
Diagnostic use only; it changes no product state.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Any

WRAP = r"""
import asyncio, faulthandler, json, signal, sys, traceback
# `kill -USR1 <owner pid>` appends every thread's Python stack to the log (no ptrace needed).
faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True)
from agent_harness.runtime import product_owner_process as p
from agent_harness.runtime import product_owner as PO
from agent_harness.providers.codex import adapter as A
from agent_harness.providers.codex import client as C
from agent_harness.core import developer_tools as DT

def log(*parts):
    print("DIAG", *parts, file=sys.stderr, flush=True)

def shape(o):
    if isinstance(o, dict):
        return {k: shape(v) for k, v in o.items()}
    if isinstance(o, list):
        return [shape(v) for v in o[:4]]
    if isinstance(o, str):
        return o if len(o) <= 48 else "str[%d]" % len(o)
    return o if isinstance(o, (int, float, bool)) or o is None else type(o).__name__

_guard = A.subscription_guard_safe
def guard(account, response, **kw):
    verdict = _guard(account, response, **kw)
    log("GUARD", kw, verdict, "account_plan", (account or {}).get("planType"),
        json.dumps(shape(response)))
    return verdict
A.subscription_guard_safe = guard

_interrupt = A.CodexAppServerAdapter._interrupt
async def interrupt(self, session, client):
    log("INTERRUPT guard_stop", getattr(session, "guard_stop", None),
        "stop_reason", getattr(session, "stop_reason", None))
    return await _interrupt(self, session, client)
A.CodexAppServerAdapter._interrupt = interrupt

_snapshot = DT.DeveloperTools._create_snapshot
def snapshot(self):
    try:
        return _snapshot(self)
    except BaseException:
        log("SNAPSHOT_FAILED", traceback.format_exc())
        raise
DT.DeveloperTools._create_snapshot = snapshot

_turn = PO.ProductRuntimeOwnerLoop._run_owner_turn
async def owner_turn(self):
    try:
        result = await _turn(self)
    except BaseException:
        log("OWNER_TURN_EXC", traceback.format_exc())
        raise
    status = getattr(result, "status", None)
    if status not in (None, "IDLE", "RECOVERING"):
        log("OWNER_TURN", status, repr(result)[:400])
    return result
PO.ProductRuntimeOwnerLoop._run_owner_turn = owner_turn

_uncertain = PO.ProductRuntimeOwnerLoop._uncertain
async def uncertain(self, reason):
    log("OWNER_UNCERTAIN", reason, traceback.format_exc())
    return await _uncertain(self, reason)
PO.ProductRuntimeOwnerLoop._uncertain = uncertain

_pv_init = C.ProtocolViolationError.__init__
def pv_init(self, *args, **kwargs):
    log("PROTOCOL_VIOLATION", repr(args)[:300])
    _pv_init(self, *args, **kwargs)
C.ProtocolViolationError.__init__ = pv_init

_readuntil = asyncio.StreamReader.readuntil
async def readuntil(self, separator=b"\n"):
    try:
        return await _readuntil(self, separator)
    except asyncio.LimitOverrunError:
        log("OVERSIZE_LINE buffered", len(self._buffer), "head", bytes(self._buffer[:160]))
        raise
asyncio.StreamReader.readuntil = readuntil

import time as _time
_make_handler = A.CodexAppServerAdapter._make_handler
def make_handler(self, session, authorizer):
    inner = _make_handler(self, session, authorizer)
    async def handler(request):
        params = request.params if isinstance(request.params, dict) else {}
        tool = params.get("tool") if request.method == "item/tool/call" else None
        started = _time.monotonic()
        try:
            result = await inner(request)
        except asyncio.CancelledError:
            elapsed = round(_time.monotonic() - started, 1)
            log("TOOL_CALL_CANCELLED", request.method, tool, "after", elapsed)
            raise
        if tool is not None:
            log("TOOL_CALL_DONE", tool, "in", round(_time.monotonic() - started, 1))
        return result
    return handler
A.CodexAppServerAdapter._make_handler = make_handler

def emit(**kwargs):
    traceback.print_exc()
    print("child failure", kwargs, file=sys.stderr, flush=True)
    return 2
p._emit_failure = emit
sys.exit(p._live_main(sys.argv[1:]))
"""

_LIVE_CHILD = "agent_harness.runtime.product_live_owner_process"


def main() -> int:
    log_path = sys.argv[1]
    operator_argv = sys.argv[2:]
    real_popen = subprocess.Popen

    class TracedPopen(real_popen):  # type: ignore[misc,valid-type]
        def __init__(self, argv: Any, *args: Any, **kwargs: Any) -> None:
            if isinstance(argv, list) and _LIVE_CHILD in argv:
                index = argv.index("-m")
                argv = [argv[0], "-I", "-c", WRAP, *argv[index + 2 :]]
                kwargs["stderr"] = open(log_path, "ab")  # noqa: SIM115
            super().__init__(argv, *args, **kwargs)

    subprocess.Popen = TracedPopen  # type: ignore[misc,assignment]
    from agent_harness.control_plane.operator import main as operator_main

    return operator_main(operator_argv)


if __name__ == "__main__":
    raise SystemExit(main())
