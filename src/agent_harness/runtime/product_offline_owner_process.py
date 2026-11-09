"""Fixed isolated child entrypoint for the private offline fake composition."""

from __future__ import annotations

from agent_harness.runtime.product_owner_process import _offline_test_main


def main() -> int:
    return _offline_test_main()


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
