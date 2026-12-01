#!/usr/bin/env bash
# Run the DCCOURTS PHP checks on the Git archive with locally installed dependencies.
set -euo pipefail
umask 077

if [[ $# != 2 ]]; then
    echo "Usage: bash scripts/drupal/php_checks.sh DRUPAL_REPO CANDIDATE_REF" >&2
    exit 2
fi
repo=$(git -C "$1" rev-parse --show-toplevel)
head=$(git -C "$repo" rev-parse --verify --end-of-options "$2^{commit}")
php=$(realpath /usr/bin/php)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
tree=$tmp/source
mkdir "$tree"
git -C "$repo" archive "$head" | tar -xf - -C "$tree"
for manifest in composer.json composer.lock; do
    if ! cmp -s "$repo/$manifest" "$tree/$manifest"; then
        echo "Local dependency checkout differs from candidate $manifest" >&2
        exit 2
    fi
done

# These paths contain the local Composer installation on this Drupal project.
mounts=()
for path in vendor web/core web/libraries web/modules/contrib web/themes/contrib; do
    if [[ ! -d "$repo/$path" || $(realpath "$repo/$path") != "$repo/$path" ||
          -e "$tree/$path" || $(realpath -m "$tree/$path") != "$tree/$path" ]]; then
        echo "Missing dependency directory or conflicting candidate path: $path" >&2
        exit 2
    fi
    mkdir -p "$tree/$path"
    mounts+=(--ro-bind "$repo/$path" "/project/$path")
done

# Composer scaffolds this entry point outside vendor. A tracked candidate copy wins.
scaffold=web/autoload_runtime.php
if [[ ! -e "$tree/$scaffold" ]]; then
    if [[ ! -f "$repo/$scaffold" || $(realpath "$repo/$scaffold") != "$repo/$scaffold" ||
          $(realpath -m "$tree/$scaffold") != "$tree/$scaffold" ]]; then
        echo "Missing or conflicting Drupal scaffold: $scaffold" >&2
        exit 2
    fi
    touch "$tree/$scaffold"
    mounts+=(--ro-bind "$repo/$scaffold" "/project/$scaffold")
fi

sandbox=(bwrap --unshare-all --die-with-parent --new-session --clearenv
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib
    --symlink usr/lib64 /lib64 --ro-bind /etc/php /etc/php --symlink "$php" /etc/alternatives/php
    --dev /dev --proc /proc --tmpfs /tmp --ro-bind "$tree" /project
    "${mounts[@]}" --chdir /project)
for tool in phpcs phpstan psalm; do
    if [[ ! -f "$repo/vendor/bin/$tool" ]]; then
        echo "Missing installed analyzer: $tool" >&2
        exit 2
    fi
done
printf 'Candidate %s (local Composer installation)\n' "$head"
"${sandbox[@]}" "$php" -v
"${sandbox[@]}" "$php" -r '
    $tools = ["squizlabs/php_codesniffer", "phpstan/phpstan", "mglaman/phpstan-drupal", "vimeo/psalm"];
    $packages = json_decode(file_get_contents("vendor/composer/installed.json"), true, flags: JSON_THROW_ON_ERROR);
    foreach ($packages["packages"] as $package) {
        if (in_array($package["name"], $tools, true)) {
            echo $package["name"], " ", $package["version"], PHP_EOL;
        }
    }
'
failed=0
check() {
    local tool=$1
    shift
    printf '\nRunning %s\n' "$tool"
    if timeout --kill-after=10s 15m "${sandbox[@]}" "$php" "vendor/bin/$tool" "$@"; then
        printf '%s PASS\n' "$tool"
    else
        printf '%s FAILED (exit %d)\n' "$tool" "$?"
        failed=1
    fi
}
check phpcs --no-cache --report=full --runtime-set ignore_warnings_on_exit true
check phpstan analyse --configuration=phpstan.neon --memory-limit=1G --no-progress
check psalm --no-cache --config=psalm_local.xml --output-format=emacs --no-progress
printf '\nSonar quality gate: remote result not queried.\n'
exit "$failed"
