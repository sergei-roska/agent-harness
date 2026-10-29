#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./launcher.sh [--port PORT] [--help]

Start the local Agent Harness Control Plane bootstrap.
  --port PORT  Bind to localhost on PORT (1-65535; default: 8000)
  --help       Show this help without syncing dependencies

UI is available at /ui/. The root redirects to it. Health is at /health and API
docs are at /docs. Product Runtime, project/task APIs and execution controls are
not connected.
EOF
}

port=8000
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
printf 'Product Runtime and project/task APIs are not connected; no execution is started.\n'
# Uvicorn's CLI consumes UVICORN_* and WEB_CONCURRENCY environment settings.
while IFS= read -r name; do
    unset "$name"
done < <(compgen -e UVICORN_)
unset WEB_CONCURRENCY FORWARDED_ALLOW_IPS
exec "$python" -I -m uvicorn agent_harness.control_plane.app:app \
    --app-dir "$root/src" --host 127.0.0.1 --port "$port"
