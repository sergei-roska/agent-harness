#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./launcher.sh [--port PORT] [--fixture-root ABSOLUTE_PATH] [--help]

Start the local Agent Harness Control Plane bootstrap.
  --port PORT                    Bind to localhost on PORT (1-65535; default: 8000)
  --fixture-root ABSOLUTE_PATH   Enable the offline test-only fixture API. An absent
                                 directory is created (mode 0700); an existing one is
                                 only validated. Without it only /api/v1/status answers.
  --help                         Show this help without syncing dependencies

UI is available at /ui/. The root redirects to it. Health is at /health, the fixture
API is under /api/v1/ and API docs are at /docs. There is no product Runtime; the
fixture Runtime runs only after an explicit START and only with the offline fake
provider.
EOF
}

port=8000
fixture_root=
while (($#)); do
    case "$1" in
        --help|-h)
            usage
            exit 0
            ;;
        --port)
            if (($# < 2)); then
                printf 'Error: --port requires a value.\n' >&2
                exit 2
            fi
            port=$2
            shift 2
            if [[ ! $port =~ ^[0-9]+$ ]]; then
                printf 'Error: port must be an integer from 1 to 65535.\n' >&2
                exit 2
            fi
            while [[ ${#port} -gt 1 && $port == 0* ]]; do
                port=${port#0}
            done
            if ((${#port} > 5)) || ((10#$port < 1 || 10#$port > 65535)); then
                printf 'Error: port must be an integer from 1 to 65535.\n' >&2
                exit 2
            fi
            ;;
        --fixture-root)
            if (($# < 2)); then
                printf 'Error: --fixture-root requires a value.\n' >&2
                exit 2
            fi
            fixture_root=$2
            shift 2
            if [[ -z $fixture_root || $fixture_root != /* || $fixture_root == *$'\n'* ]]; then
                printf 'Error: --fixture-root must be a non-empty absolute path.\n' >&2
                exit 2
            fi
            ;;
        *)
            printf 'Error: unknown option: %s\n' "$1" >&2
            exit 2
            ;;
    esac
done

script_path=${BASH_SOURCE[0]}
if [[ $script_path == */* ]]; then
    script_dir=${script_path%/*}
else
    script_dir=.
fi
root=$(cd -- "$script_dir" && pwd -P)
for prerequisite in pyproject.toml uv.lock .python-version; do
    if [[ ! -f $root/$prerequisite ]]; then
        printf 'Error: required project file is missing: %s\n' "$root/$prerequisite" >&2
        exit 1
    fi
done
if ! command -v uv >/dev/null 2>&1; then
    printf 'Error: uv is required. Install uv 0.11.3, then retry.\n' >&2
    exit 127
fi

IFS= read -r python_version < "$root/.python-version"
if [[ -z $python_version ]]; then
    printf 'Error: .python-version is empty.\n' >&2
    exit 1
fi

export UV_PROJECT_ENVIRONMENT="$root/.venv"
uv sync --locked --project "$root" --python "$python_version"

python="$root/.venv/bin/python"
if [[ ! -x $python ]]; then
    printf 'Error: locked environment did not provide an executable Python at %s\n' "$python" >&2
    exit 1
fi

printf 'Agent Harness Control Plane: http://127.0.0.1:%s/\n' "$port"
printf 'UI: http://127.0.0.1:%s/ui/\n' "$port"
printf 'API docs: http://127.0.0.1:%s/docs\n' "$port"
printf 'Health: http://127.0.0.1:%s/health\n' "$port"
printf 'API status: http://127.0.0.1:%s/api/v1/status\n' "$port"
if [[ -n $fixture_root ]]; then
    printf 'Fixture API enabled for the offline test-only fixture Runtime root: %s\n' "$fixture_root"
    printf 'No execution starts until an explicit Runtime START.\n'
else
    printf 'Fixture API is not configured (pass --fixture-root ABSOLUTE_PATH); no execution is started.\n'
fi
# Uvicorn's CLI consumes UVICORN_* and WEB_CONCURRENCY environment settings.
while IFS= read -r name; do
    unset "$name"
done < <(compgen -e UVICORN_)
unset WEB_CONCURRENCY FORWARDED_ALLOW_IPS
serve_arguments=(--port "$port")
if [[ -n $fixture_root ]]; then
    serve_arguments+=(--fixture-root "$fixture_root")
fi
exec "$python" -I -m agent_harness.control_plane.serve "${serve_arguments[@]}"
