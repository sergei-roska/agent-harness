"""Fixed isolated child entrypoint for the explicit live Codex composition."""

from __future__ import annotations

from agent_harness.runtime.product_owner_process import _live_main


def main() -> int:
    return _live_main()


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
