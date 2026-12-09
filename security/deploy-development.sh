#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Ejecutar desde el checkout aislado, bajo el flock del workflow.
candidate=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
live=$(cd -- "$1" && pwd -P)
export RELEASE_SHA="$2" GAM_SECURITY_DEPLOY_TOKEN="$3" DEMO_DB_RESET_ENABLED=false
[[ "$candidate" != "$live" && "$RELEASE_SHA" =~ ^[a-f0-9]{40}$ &&
   "$GAM_SECURITY_DEPLOY_TOKEN" =~ ^[0-9]+-[0-9]+$ ]]
cd "$candidate"

reports="$candidate/.security-reports/scan.deploy-$GAM_SECURITY_DEPLOY_TOKEN"
archive="$live/.security-reports/deploy-$GAM_SECURITY_DEPLOY_TOKEN.tar.gz"
[[ ! -L "$live/.security-reports" && ! -e "$archive" && ! -L "$archive" && ! -e "$reports" ]]
mkdir -p -- "$live/.security-reports"
stage=preflight
exported=false

finish() {
    local result=$?
    trap - EXIT
    set +e
    mkdir -p -- "$reports" || exit 20
    if [[ "$exported" != true ]]; then
        python3 -B security/export-artifacts.py "$reports" >&2 || result=20
    fi
    printf '{"release_sha":"%s","stage":"%s","exit_code":%d}\n' "$RELEASE_SHA" "$stage" "$result" \
        > "$reports/deployment-status.json" || exit 20
    printf 'Despliegue GAM: etapa=%s código=%d\n' "$stage" "$result" >&2
    local files=(deployment-status.json) file
    for file in summary.json summary.md artifacts deployed-images.json; do
        [[ ! -e "$reports/$file" ]] || files+=("$file")
    done
    (
        set -o noclobber
        tar -czf - -C "$reports" "${files[@]}" > "$archive"
    ) || exit 20
    cat -- "$archive" >&3 || exit 20
    exit "$result"
}
trap finish EXIT
trap 'exit 20' INT TERM
exec 3>&1

verify_pins() {
    local directory=$1 verify_remote=$2 repo mode type expected path
    local -a fetch_args
    for repo in GAM-Backend GAM-Frontend; do
        read -r mode type expected path < <(git -C "$directory" ls-tree HEAD -- "$repo")
        [[ "$mode" == 160000 && "$type" == commit && "$path" == "$repo" &&
           "$(git -C "$directory/$repo" rev-parse --show-toplevel)" == "$directory/$repo" &&
           "$(git -C "$directory/$repo" rev-parse HEAD)" == "$expected" ]]
        if [[ "$verify_remote" == true ]]; then
            fetch_args=(--no-tags)
            if [[ "$(git -C "$directory/$repo" rev-parse --is-shallow-repository)" == true ]]; then
                fetch_args+=(--unshallow)
            fi
            GIT_TERMINAL_PROMPT=0 git -C "$directory/$repo" -c credential.helper= fetch "${fetch_args[@]}" \
                "https://github.com/ProyectoGAM/$repo.git" refs/heads/main
            git -C "$directory/$repo" merge-base --is-ancestor "$expected" FETCH_HEAD || {
                echo "El gitlink de $repo no está integrado en su main remoto." >&2
                return 20
            }
        fi
    done
}

main() {
    local inventory=security/production-inventory.py
    local manifest="$reports/production-images.json" override="$reports/compose-pinned.json"
    local live_status
    export GAM_PRODUCTION_ENV_FILE="$live/.env.development" GAM_SECURITY_DEVELOPMENT=true
    test -f "$GAM_PRODUCTION_ENV_FILE"
    test "$(git rev-parse HEAD)" = "$RELEASE_SHA"
    live_status=$(git -C "$live" status --porcelain)
    test -z "$live_status"
    stage=submodules
    git submodule update --init --recursive </dev/null
    verify_pins "$candidate" true

    local -a compose=(docker compose --env-file "$GAM_PRODUCTION_ENV_FILE" -f compose.prod.yaml -f compose.deployment-development.yaml)
    stage=edge
    "${compose[@]}" config --format json | python3 -B security/check-development-edge.py
    stage=build
    # Construir todo el grafo (incluido frontend-build), sin iniciar servicios.
    COMPOSE_BAKE=true "${compose[@]}" build </dev/null > "$candidate/.build.log" 2>&1
    stage=scan
    bash security/run.sh images </dev/null
    stage=sanitize
    python3 -B security/export-artifacts.py "$reports"
    exported=true

    stage=pin
    "${compose[@]}" config --format json |
        python3 -B "$inventory" plan | python3 -B "$inventory" resolve | diff - "$manifest"
    python3 -B "$inventory" pin < "$manifest" > "$override"
    local -a pinned=("${compose[@]}" -f "$override")
    "${pinned[@]}" config --format json | python3 -B "$inventory" verify-pin "$manifest"
    "${pinned[@]}" run --rm --no-deps --pull never -T nginx nginx -t </dev/null > "$candidate/.nginx.log" 2>&1

    # El checkout vivo también aloja archivos montados (OpenAPI). No tocarlo antes del gate.
    stage=promote
    git -C "$live" fetch --no-tags origin refs/heads/main:refs/remotes/origin/main </dev/null
    test "$(git -C "$live" rev-parse refs/remotes/origin/main)" = "$RELEASE_SHA"
    live_status=$(git -C "$live" status --porcelain)
    test -z "$live_status"
    git -C "$live" switch --detach "$RELEASE_SHA"
    git -C "$live" submodule update --init --recursive </dev/null
    verify_pins "$live" false
    # Los bind mounts son públicos; el checkout bajo umask 077 los crea ilegibles para los contenedores.
    chmod a+r "$live/docker/nginx/development.conf.template" "$live/docker/nginx/development-laravel.conf"
    chmod -R a+rX "$live/GAM-Backend/contracts/openapi"
    pinned=(docker compose --env-file "$GAM_PRODUCTION_ENV_FILE" -f "$live/compose.prod.yaml" -f "$live/compose.deployment-development.yaml" -f "$override")
    "${pinned[@]}" config --format json | python3 -B "$inventory" verify-pin "$manifest"

    stage=live-nginx
    "${pinned[@]}" run --rm --no-deps --pull never -T nginx nginx -t </dev/null > "$candidate/.nginx-live.log" 2>&1
    stage=up
    "${pinned[@]}" up -d --no-build --pull never --wait --remove-orphans </dev/null > "$candidate/.up.log" 2>&1
    stage=readback
    "${pinned[@]}" ps --all --quiet | python3 -B "$inventory" containers > "$reports/deployed-images.json"
    python3 -B "$inventory" verify-running "$manifest" < "$reports/deployed-images.json"
    stage=complete
}

# Compose puede incluir valores del dotenv en diagnósticos de parseo.
main > "$candidate/.deploy.log" 2>&1
