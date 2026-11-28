#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./launcher.sh [--port PORT] [--fixture-root ABSOLUTE_PATH |
  --product-state-root ABSOLUTE_PATH --product-runtime-id ID
  --product-snapshot-binding PROJECT:REVISION:SNAPSHOT ...] [--help]

Start the local Agent Harness Control Plane bootstrap.
  --port PORT                    Bind to localhost on PORT (1-65535; default: 8000)
  --fixture-root ABSOLUTE_PATH   Enable the offline test-only fixture API. An absent
                                 directory is created (mode 0700); an existing one is
                                 only validated. Without it only /api/v1/status answers.
  --product-state-root ABSOLUTE_PATH
                                 Enable the Product API using an existing Product Runtime root.
                                 It is never created or migrated.
  --product-runtime-id ID        Product Runtime identity for the existing root.
  --product-snapshot-binding PROJECT:REVISION:SNAPSHOT
                                 Server-owned existing snapshot binding; repeat per Project.
  --help                         Show this help without syncing dependencies

UI is available at /ui/. The root redirects to it. Health is at /health, APIs are
under /api/v1/, and API docs are at /docs. Fixture and Product roots cannot be enabled
together. Product mode queues submissions and exposes explicit Runtime START/STOP controls.
START defaults to Fixed fake (offline); selecting Codex (live) is separate and confirmed because
it may dispatch queued Tasks and consume provider quota. Product resources must already exist and
have the selected snapshots bound to exact Project revisions. Ordinary status reads start no provider.
EOF
}

port=8000
fixture_root=
product_state_root=
product_runtime_id=
product_snapshot_bindings=()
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
        --product-state-root)
            if (($# < 2)); then
                printf 'Error: --product-state-root requires a value.\n' >&2
                exit 2
            fi
            product_state_root=$2
            shift 2
            if [[ -z $product_state_root || $product_state_root != /* || $product_state_root == *$'\n'* ]]; then
                printf 'Error: --product-state-root must be a non-empty absolute path.\n' >&2
                exit 2
            fi
            ;;
        --product-runtime-id)
            if (($# < 2)); then
                printf 'Error: --product-runtime-id requires a value.\n' >&2
                exit 2
            fi
            product_runtime_id=$2
            shift 2
            if [[ -z $product_runtime_id || $product_runtime_id == *$'\n'* ]]; then
                printf 'Error: --product-runtime-id must be non-empty.\n' >&2
                exit 2
            fi
            ;;
        --product-snapshot-binding)
            if (($# < 2)); then
                printf 'Error: --product-snapshot-binding requires a value.\n' >&2
                exit 2
            fi
            product_snapshot_bindings+=("$2")
            shift 2
            if [[ -z ${product_snapshot_bindings[-1]} || ${product_snapshot_bindings[-1]} == *$'\n'* ]]; then
                printf 'Error: --product-snapshot-binding must be non-empty.\n' >&2
                exit 2
            fi
            ;;
        *)
            printf 'Error: unknown option: %s\n' "$1" >&2
            exit 2
            ;;
    esac
done

if [[ -n $fixture_root && -n $product_state_root ]]; then
    printf 'Error: --fixture-root and --product-state-root are mutually exclusive.\n' >&2
    exit 2
fi
if [[ -n $product_state_root ]]; then
    if [[ -z $product_runtime_id || ${#product_snapshot_bindings[@]} -lt 1 || ${#product_snapshot_bindings[@]} -gt 16 ]]; then
        printf 'Error: Product mode requires a Runtime ID and 1 to 16 snapshot bindings.\n' >&2
        exit 2
    fi
elif [[ -n $product_runtime_id || ${#product_snapshot_bindings[@]} -gt 0 ]]; then
    printf 'Error: Product Runtime ID and snapshot bindings require --product-state-root.\n' >&2
    exit 2
fi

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
if [[ -n $product_state_root ]]; then
    printf 'Queue-only Product API enabled for existing Runtime %s; no Runtime is started.\n' "$product_runtime_id"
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
if [[ -n $product_state_root ]]; then
    serve_arguments+=(--product-state-root "$product_state_root" --product-runtime-id "$product_runtime_id")
    for binding in "${product_snapshot_bindings[@]}"; do
        serve_arguments+=(--product-snapshot-binding "$binding")
    done
fi
exec "$python" -I -m agent_harness.control_plane.serve "${serve_arguments[@]}"
