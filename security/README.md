# Suite SSDLC de GAM

Instalá Docker Engine con Compose v2.24.4 o posterior, Bash, Git, Python 3 y `timeout` de GNU coreutils. Las imágenes apuntan a Linux amd64. En equipos ARM, Docker necesita emulación. Inicializá los submódulos antes de iniciar la suite.

```bash
git submodule update --init --recursive
bash security/run.sh code
bash security/run.sh code backend
bash security/run.sh code frontend
bash security/run.sh all
```

El análisis toma los archivos versionados en el `HEAD` de cada submódulo presente. Para probar cambios locales, usá un commit de trabajo. En GitHub Actions se comprueban los SHA de entrada. El modo `code` ejecuta Semgrep y Trivy sobre el código y los locks. El modo `all` también construye los runtimes, analiza las imágenes, verifica el Compose de producción sin secretos reales y ejecuta el recorrido HTTP fijo y pasivo de ZAP en redes internas.

La suite completa crea cuentas, unidades productivas y un dispositivo sintéticos en la base descartable. Las pruebas HTTP comprueban credenciales inválidas, autorización, revocación y acceso PIN con separación entre unidades, incluido el inventario. Crean un cliente y comprueban un ajuste de 12,625 UYU, su reintento idempotente, el conflicto por versión y la existencia de un solo movimiento. Verifican que una ficha inválida y un reparto inválido no modifiquen sus listados. Las contraseñas y credenciales de dispositivo se generan por corrida y no se incluyen en los reportes. ZAP analiza pasivamente las cinco rutas públicas configuradas. Las pruebas HTTP autenticadas recorren la aplicación directamente y el informe identifica sus resultados por nombre.

Cada corrida guarda sus resultados debajo de `.security-reports/`. El código 0 indica éxito, 10 indica un hallazgo bloqueante y 20 indica una prueba incompleta o un error operativo. Abrí `summary.md` para ubicar la etapa. CI publica los resúmenes y el JSON por herramienta con todas las ocurrencias en `artifacts/`. No se adjuntan logs, código fuente capturado, configuración de imagen con variables de entorno, ni evidencia/datos de solicitudes ZAP. Los originales crudos siguen siendo locales.

En `all`, el inventario se deriva del Compose raíz renderizado: cada servicio ejecutable necesita una referencia explícita, y un contexto de build sin imagen ni réplicas (como `frontend-build`) no se cuenta como runtime. Quedan ligados servicio, referencia, ID de configuración y RepoDigests disponibles. Trivy analiza una vez cada ID productivo e incluye el Nginx raíz; una ausencia o un ID distinto del esperado da código 20. Los avisos altos o críticos bloquean. El fixture pasivo es adicional y no reemplaza ese inventario.

## Comparar con el servidor sin desplegar

`deployment-evidence.py` usa `git status --no-optional-locks`, lecturas de Docker y solicitudes HEAD. Nunca lee el contenido de `.env.production`. Informa el proyecto `gam-prod`; un stack anterior con otro proyecto se verá vacío y no debe declararse verificado. Usa el valor real de `VPS_DEPLOY_DIR` (no la ruta de este checkout) y el destino/identidad elegidos por operación. Los siguientes comandos se ejecutan desde la copia local del repositorio, con Bash; los nombres de variables se completan localmente, no se comparten credenciales:

```bash
printf -v command 'python3 - %q %q' "$NETUY_GAM_DIR" app.huevosdesanjose.uy
ssh -o StrictHostKeyChecking=yes -p "${NETUY_PORT:-22}" "$NETUY_TARGET" "$command" \
  < security/deployment-evidence.py > evidence-netuy.json

printf -v command 'python3 - %q %q' "$HETZNER_GAM_DIR" gam.gyabisito.dev
ssh -o StrictHostKeyChecking=yes -p "${HETZNER_PORT:-22}" "$HETZNER_TARGET" "$command" \
  < security/deployment-evidence.py > evidence-hetzner.json
```

Opcionalmente, si operador ya dejó en el host el manifiesto de un escaneo exitoso, agregar `--manifest /ruta/verificada/production-images.json` al comando remoto. Comparar el ID (o digest de manifiesto) por servicio, no por tag; validar que no falten servicios, que salud/estado sean los esperados y que coincidan las tres revisiones. La prueba de origen intenta `127.0.0.1:443` con TLS validado; si el host no sirve TLS local no se puede atribuir la diferencia de cabeceras a Cloudflare, Nginx o al proxy a partir de esa prueba.

## Si el servidor reconstruye: gate manual antes de `up`

Solo durante una ventana de despliegue autorizada, mantener el lock del flujo existente (`$HOME/.gam-vps-production.lock`) durante todo el proceso. Desde `VPS_DEPLOY_DIR`, los siguientes pasos suponen un checkout limpio ya fijado en el SHA autorizado, con gitlinks correctos. `build` **solo** construye; no ejecutar `up` si el análisis o la identidad fallan:

```bash
set -euo pipefail
export RELEASE_SHA="$(git rev-parse HEAD)" DEMO_DB_RESET_ENABLED=false
compose=(docker compose --env-file .env.production -f compose.prod.yaml)
COMPOSE_BAKE=true "${compose[@]}" build
GAM_PRODUCTION_ENV_FILE=.env.production bash security/run.sh images
# Guardar production-images.json y summary.json de la corrida recién impresa.
# Antes de un up autorizado: confirmar que los tags aún nombran los mismos IDs.
manifest=/ruta/de/la/corrida/production-images.json
"${compose[@]}" config --format json | python3 security/production-inventory.py plan \
  | python3 security/production-inventory.py resolve | diff - "$manifest"
```

El modo `images` solo analiza las imágenes locales resueltas por el Compose real; no construye las imágenes de GAM, no ejecuta la aplicación ni abre DAST. Escribe reportes locales y usa contenedores aislados de Trivy. Si manifiesto, gate, Nginx y autorización coinciden, el flujo existente puede ejecutar `docker compose --env-file .env.production -f compose.prod.yaml up -d --no-build --wait --remove-orphans` y luego hacer el readback. Alternativa posterior: publicar exactamente los artefactos escaneados y desplegarlos por RepoDigest; compartir el SHA Git no alcanza. No se cambió el disparador automático de despliegue: antes de publicar en `main`, el responsable debe decidir cómo exigir el gate en su ventana de release.

En cada ejecución de seguridad de un componente, Actions obtiene el `main` vigente de Granja-Milpa y conserva el SHA resuelto durante toda la corrida. En la suite completa, el submódulo compañero corresponde al gitlink de ese commit. Los pushes a `main` del repositorio raíz ejecutan la suite completa antes de desplegar sus submódulos fijados. Las revisiones del proxy, TLS, backups y artefacto desplegado requieren evidencia aparte. [Registro de riesgos](../docs/seguridad-gam.md)
