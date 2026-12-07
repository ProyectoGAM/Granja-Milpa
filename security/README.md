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

En `all`, el inventario se deriva del Compose raíz renderizado: cada servicio ejecutable necesita una referencia explícita, y un contexto de build sin imagen ni réplicas (como `frontend-build`) no se cuenta como runtime. Quedan ligados el servicio, la referencia, el ID de Docker y los RepoDigests disponibles. Docker clásico identifica la configuración; con containerd el ID puede identificar un manifiesto o índice OCI. Trivy analiza una vez cada ID productivo, incluido Nginx. La prueba `production-image-<id>.json` registra los SHA-256 del archivo, de la configuración que debe reportar Trivy y del manifiesto OCI cuando corresponda. Una imagen, prueba o informe incorrecto o ausente da código 20. El ID fijado para desplegar sigue siendo el de Docker. Los avisos altos o críticos bloquean. El fixture pasivo es adicional y no reemplaza ese inventario.

Para comprobar un archivo ya exportado por ID sin ejecutar Trivy: `python3 security/production-inventory.py archive <docker-id> <image.tar>`.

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

## Si el servidor reconstruye: gate automatizado antes de `up`

Para una entrega autorizada, usar el workflow **Desplegar GAM**, manualmente sobre `main`. La comprobación en un push a `main` solo verifica. La secuencia completa está en [Corte definitivo de GAM](../docs/corte-definitivo.md).

`deploy-release.sh` usa el lock existente y un checkout aislado para verificar gitlinks, ejecutar el build con Compose Bake y llamar a `run.sh images` con el entorno de despliegue. En este modo **todos** los hallazgos de imagen HIGH/CRITICAL bloquean (sin excepciones). Si hay un bloqueo, no se toca el checkout activo ni se inicia Nginx de prueba ni ningún servicio nuevo. Docker Compose se invoca después con `--no-build --pull never` y una configuración temporal fijada a los IDs escaneados, no a tags mutables. Se comprueban los IDs y el estado de los contenedores al terminar. Esto no ofrece rollback automático si falla el arranque después de la promoción.

Los resúmenes, manifiestos y reportes completos saneados quedan en `.security-reports/deploy-<run>-<attempt>.tar.gz` del host y en el artefacto de Actions. Los logs de Compose y el contenido de dotenv no se envían a Actions. Los reportes de Semgrep/SCA/ZAP corresponden a la etapa de integración, no a una segunda auditoría sobre la VPS. La construcción necesita Compose con Buildx/Bake funcional (verificado con Compose 2.34).

En cada ejecución de seguridad de un componente, Actions obtiene el `main` vigente de Granja-Milpa y conserva el SHA resuelto durante toda la corrida. En la suite completa, el submódulo compañero corresponde al gitlink de ese commit. Las revisiones efectivas del proxy, TLS y backups requieren evidencia aparte. [Registro de riesgos](../docs/seguridad-gam.md)
