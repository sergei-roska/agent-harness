"""Fixed isolated child entrypoint for the private systemd fake-owner test composition."""

from __future__ import annotations

from agent_harness.runtime.product_owner_process import _systemd_test_main


def main() -> int:
    return _systemd_test_main()


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
