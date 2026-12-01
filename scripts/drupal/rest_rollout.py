"""Review deleted Drupal REST plugin files in a pull request using local Git objects."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def commit(repo: Path, ref: str) -> str:
    return (
        git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    )


def review(repo: Path, target: str, candidate: str) -> int:
    head = commit(repo, candidate)
    base = git(repo, "merge-base", commit(repo, target), head).decode().strip()
    print(f"REST plugin deletion review {base[:12]}..{head[:12]}")
    deleted = git(repo, "diff", "--no-renames", "--diff-filter=D", "--name-only", "-z", base, head)
    paths = [os.fsdecode(name) for name in deleted.split(b"\0") if name]
    plugins = [
        path
        for path in paths
        if "/src/Plugin/rest/resource/" in "/" + path and path.endswith(".php")
    ]
    if not plugins:
        print("No REST plugin file deletions found.")
        return 0

    configs: dict[bytes, list[str]] = {}
    for path in paths:
        if not Path(path).match("rest.resource.*.yml"):
            continue
        data = git(repo, "show", f"{base}:{path}")
        match = re.search(rb"""(?m)^plugin_id:\s*['"]?([\w:.-]+)['"]?[ \t]*$""", data)
        if match:
            configs.setdefault(match[1], []).append(path)

    for path in plugins:
        before = git(repo, "show", f"{base}:{path}")
        pattern = (
            rb"""(?:@RestResource\(|#\[RestResource\()\s*\*?\s*id"""
            rb"""\s*[=:]\s*['"]([\w:.-]+)['"]"""
        )
        match = re.search(pattern, before)
        removed = configs.get(match[1], []) if match else []
        print(path)
        for config in removed:
            print(f"  Split deployment: first import deletion of {config} with plugin present.")
    print("Hold plugin removal until each target's active configuration is verified.")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("target", help="PR destination ref")
    parser.add_argument("candidate", help="PR source ref")
    args = parser.parse_args()
    try:
        return review(args.repo, args.target, args.candidate)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Review unavailable: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
