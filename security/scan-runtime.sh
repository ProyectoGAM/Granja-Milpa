# Sourced by run.sh. The caller owns the scratch directory and Compose project.
production_compose() (
    cd "$scratch/$1"
    shift
    export RELEASE_SHA="$project" EDGE_NETWORK=fixture-edge APP_URL=https://web.test
    export APP_KEY="$GAM_SECURITY_APP_KEY" DB_DATABASE=fixture DB_USERNAME=fixture DB_PASSWORD=fixture
    export GAM_REDIS_PASSWORD=fixture SESSION_DOMAIN=web.test IDENTITY_PIN_PEPPER=fixture
    export SANCTUM_STATEFUL_DOMAINS=web.test DEMO_DB_RESET_ENABLED=false DOCKER_DEFAULT_PLATFORM=linux/amd64
    export GAM_DOMAIN=web.test GAM_ACME_DIRECTORY=https://acme.invalid/directory
    timeout 900 docker compose --env-file /dev/null -p "$project" -f compose.prod.yaml "$@"
)

scan_production() {
    local -a compose_prod
    if [[ "$mode" == all ]]; then
        mkdir -p "$scratch/release"
        if ! git archive HEAD compose.prod.yaml docker/nginx | tar -xf - -C "$scratch/release"; then
            record_failure 'No se pudo preparar el Compose raíz'
            return
        fi
        ln -s ../backend "$scratch/release/GAM-Backend"
        ln -s ../frontend "$scratch/release/GAM-Frontend"
        compose_prod=(production_compose release)
    else
        compose_prod=(docker compose --env-file "${GAM_PRODUCTION_ENV_FILE:-.env.production}" -f compose.prod.yaml)
        if [[ "${GAM_SECURITY_DEVELOPMENT:-false}" == true ]]; then
            compose_prod+=(-f compose.deployment-development.yaml)
        fi
    fi

    local inventory=security/production-inventory.py plan="$reports/production-expected.json"
    if ! "${compose_prod[@]}" config --format json 2> "$reports/production-compose.log" |
        python3 "$inventory" plan > "$plan"; then
        record_failure 'No se pudo resolver el inventario productivo'
        return
    fi
    local name ref action id check_log="$reports/production-nginx.log"
    if [[ "$mode" == all ]]; then
        if ! python3 "$inventory" build-list < "$plan" > "$scratch/production-build.tsv"; then
            record_failure 'No se pudo preparar la lista de imágenes productivas'
            return
        fi
        # Bake necesita el grafo completo, incluido frontend-build (scale:0).
        if ! COMPOSE_BAKE=true "${compose_prod[@]}" build > "$reports/production-build.log" 2>&1; then
            record_failure 'No se pudo construir el grafo productivo de Compose'
            return
        fi
        if docker image inspect "$project-frontend-build" >/dev/null 2>&1; then
            built_images+=("$project-frontend-build")
        fi
        while IFS=$'\t' read -r name ref action; do
            if [[ "$action" == build ]]; then
                built_images+=("$ref")
            elif ! timeout 360 docker pull --platform linux/amd64 "$ref" > "$reports/production-pull-$name.log" 2>&1; then
                record_failure "No se pudo descargar la imagen productiva de $name"
                return
            fi
        done < "$scratch/production-build.tsv"
    fi

    local manifest="$reports/production-images.json"
    if ! python3 "$inventory" resolve < "$plan" > "$manifest" ||
       ! python3 -c 'import json, sys; print(*sorted({entry["id"] for entry in json.load(sys.stdin).values()}), sep="\n")' \
           < "$manifest" > "$scratch/production-ids.txt"; then
        record_failure 'Faltan imágenes productivas construidas o descargadas'
        return
    fi
    if [[ "$mode" == all ]]; then
        id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["nginx"]["id"])' < "$manifest")
        if ! timeout 60 docker run --rm --network none --read-only --cap-drop ALL \
            --security-opt no-new-privileges --tmpfs /tmp:rw,noexec,nosuid,uid=101,gid=101,mode=0700 \
            --tmpfs /var/lib/nginx/acme:rw,nosuid,uid=101,gid=101,mode=0700 \
            -e GAM_DOMAIN=web.test -e GAM_ACME_DIRECTORY=https://acme.invalid/directory "$id" nginx -t > "$check_log" 2>&1; then
            record_failure 'Falló nginx -t sobre la imagen productiva analizada'
        fi
    fi
    while read -r id; do
        name="image-prod-${id#sha256:}"
        if ! docker image save -o "$scratch/image.tar" "$id"; then
            record_failure "No se pudo exportar la imagen productiva $id"
            continue
        fi
        if ! python3 "$inventory" archive "$id" "$scratch/image.tar" > "$reports/production-image-${id#sha256:}.json" \
            2> "$reports/$name-archive.log"; then
            record_failure "El archivo exportado no coincide con la imagen productiva $id"
            unlink "$scratch/image.tar"
            continue
        fi
        chmod 644 "$scratch/image.tar"
        run_tool trivy image --skip-db-update --input /input/image.tar --scanners vuln --list-all-pkgs --format json \
            > "$reports/$name.json" 2> "$reports/$name.log" || record_failure "No se pudo analizar la imagen productiva $id"
        unlink "$scratch/image.tar"
    done < "$scratch/production-ids.txt"
    if ! python3 "$inventory" resolve < "$plan" > "$scratch/production-images-at-end.json" ||
       ! cmp -s "$manifest" "$scratch/production-images-at-end.json"; then
        record_failure 'El inventario de imágenes cambió durante el escaneo'
    fi
}

scan_runtime() {
    local model
    for model in backend frontend; do
        if ! production_compose "$model" config --format json > "$scratch/production-$model.json" ||
           ! python3 security/check-compose.py "$model" < "$scratch/production-$model.json" > "$reports/hardening-$model.log" 2>&1; then
            record_failure "Hardening de Compose falló para $model"
            return
        fi
    done
    if ! "${compose[@]}" config --format json | python3 security/check-compose.py fixture \
        > "$reports/hardening-fixture.log" 2>&1; then
        record_failure 'La configuración de DAST no está aislada'
        return
    fi

    local refs
    refs=$(python3 -c 'import json, sys; services = json.load(open(sys.argv[1]))["services"]; print(*(services[n]["image"] for n in ("postgres", "redis", "swagger-ui", "gateway")), sep="\n")' "$scratch/production-backend.json") || {
        record_failure 'No se pudo obtener el inventario de imágenes de producción'
        return
    }
    local auxiliary=()
    mapfile -t auxiliary <<< "$refs"
    local images=("$GAM_SECURITY_API" "$GAM_SECURITY_WEB" "${auxiliary[@]}")
    local name ref id alias service container
    local -A image_ids=()
    for name in backend frontend; do
        ref=$GAM_SECURITY_API
        [[ "$name" == backend ]] || ref=$GAM_SECURITY_WEB
        if ! timeout 900 docker build --platform linux/amd64 --provenance=false --target runtime -t "$ref" "$scratch/$name" \
            > "$reports/build-$name.log" 2>&1; then
            record_failure "No se pudo construir runtime $name"
            return
        fi
        built_images+=("$ref")
    done

    local names=(backend frontend postgres redis swagger gateway)
    local services=(api web postgres redis swagger-ui gateway)
    for index in "${!images[@]}"; do
        ref=${images[index]}
        name=${names[index]}
        if (( index >= 2 )); then
            if python3 -c 'import json, sys; sys.exit(not json.load(open(sys.argv[1]))["services"][sys.argv[2]].get("build"))' \
                "$scratch/production-backend.json" "${services[index]}"; then
                if ! production_compose backend build "${services[index]}" > "$reports/build-$name.log" 2>&1 &&
                   ! production_compose backend build "${services[index]}" >> "$reports/build-$name.log" 2>&1; then
                    local reason='revisar el log local'
                    if grep -Eqi 'no space left|not enough space' "$reports/build-$name.log"; then
                        reason='espacio insuficiente en el runner'
                    elif grep -Eqi '429|toomanyrequests|rate limit' "$reports/build-$name.log"; then
                        reason='límite de peticiones del registro'
                    elif grep -Eqi 'transient error|dial tcp|timed out|TLS handshake|failed to resolve' "$reports/build-$name.log"; then
                        reason='conectividad con el registro o repositorio de paquetes'
                    fi
                    record_failure "No se pudo construir $name ($reason)"
                    return
                fi
                built_images+=("$ref")
            elif ! docker pull --platform linux/amd64 "$ref" > "$reports/pull-$name.log" 2>&1; then
                record_failure "No se pudo descargar $name"
                return
            fi
        fi
        id=$(docker image inspect --format '{{.Id}}' "$ref") || { record_failure "Imagen ausente: $name"; return; }
        image_ids[$name]=$id
        printf '%s %s %s\n' "$name" "$ref" "$id" >> "$reports/images.txt"
        if (( index >= 2 )); then
            alias="gam-security-$name:$project"
            if ! docker image tag "$id" "$alias"; then
                record_failure "No se pudo fijar la imagen $name"
                return
            fi
            export "GAM_SECURITY_${name^^}=$alias"
            built_images+=("$alias")
        fi
        if (( index < 2 )); then
            local user
            user=$(docker image inspect --format '{{.Config.User}}' "$id")
            if [[ -z "$user" || "$user" == root* || "$user" == 0 || "$user" == 0:* ]]; then
                record_failure "El runtime $name no declara un usuario sin privilegios"
            fi
        fi
        if docker image save -o "$scratch/image.tar" "$id"; then
            chmod 644 "$scratch/image.tar"
            run_tool trivy image --skip-db-update --input /input/image.tar --scanners vuln \
                --list-all-pkgs --format json > "$reports/image-$name.json" 2> "$reports/image-$name.log" ||
                record_failure "No se pudo escanear $name"
            unlink "$scratch/image.tar"
        else
            record_failure "No se pudo exportar $name"
        fi
    done

    if ! "${compose[@]}" up -d --wait --wait-timeout 180 web > "$reports/fixture.log" 2>&1; then
        "${compose[@]}" logs --no-color >> "$reports/fixture.log" 2>&1
        record_failure 'El entorno HTTP no inició'
        return
    fi
    for service in api app-init web postgres redis swagger-ui gateway; do
        name=$service
        case "$service" in
            api|app-init) name=backend ;;
            web) name=frontend ;;
            swagger-ui) name=swagger ;;
        esac
        container=$("${compose[@]}" ps -aq "$service")
        if [[ -z "$container" ]] || [[ $(docker inspect --format '{{.Image}}' "$container") != "${image_ids[$name]}" ]]; then
            record_failure "El fixture $service no está ejecutando la imagen analizada"
            return
        fi
    done

    local fixture_password device_secret fixture_ids
    fixture_password=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
    device_secret=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
    if ! "${compose[@]}" exec -T -e GAM_SECURITY_FIXTURE_PASSWORD="$fixture_password" -e GAM_SECURITY_DEVICE_SECRET="$device_secret" api php < security/seed-http.php > "$reports/auth-seed.log" 2>&1; then
        record_failure 'No se pudo preparar el fixture de identidad'
        return
    fi
    fixture_ids=$(cat "$reports/auth-seed.log")
    local auth_status=0
    "${compose[@]}" exec -T -e GAM_SECURITY_FIXTURE_PASSWORD="$fixture_password" -e GAM_SECURITY_DEVICE_SECRET="$device_secret" -e GAM_SECURITY_FIXTURE_IDS="$fixture_ids" api php < security/check-authenticated.php > "$reports/http-auth.json" 2> "$reports/http-auth.log" || auth_status=$?
    unset fixture_password device_secret fixture_ids
    if (( auth_status != 0 && auth_status != 10 )); then
        record_failure 'No se completaron las pruebas HTTP autenticadas'
        return
    fi

    local probe_status=0
    "${compose[@]}" exec -T api php < security/check-http.php > "$reports/http.json" || probe_status=$?
    if (( probe_status != 0 )); then
        (( probe_status == 10 )) || record_failure 'Falló el transporte de la prueba HTTP'
        return
    fi

    if ! timeout 180 "${compose[@]}" up --no-deps --exit-code-from zap zap > "$reports/zap.log" 2>&1; then
        record_failure 'ZAP no completó el análisis pasivo'
        return
    fi
    "${compose[@]}" cp zap:/tmp/zap.json "$reports/zap.json" ||
        record_failure 'ZAP no generó el reporte esperado'
}
