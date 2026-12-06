# Corte definitivo de GAM — integración y despliegue

**No desplegar todavía.** Las ramas candidatas existían en GitHub al verificar sus refs públicas el 06/12/2026. El corte raíz inicial fijaba al backend anterior; no utilizarlo como prueba de que llegó `fix/tests`.

| Repositorio | Rama publicada al verificar | SHA | `main` observado |
| --- | --- | --- | --- |
| GAM-Backend | `fix/tests` | `1739cbca8441c58830341f86e8407862212f73f0` | `1b6fcedbc2d04950d9478216b05079d90efeee36` |
| GAM-Frontend | `fix/security` | `ddd1b1bdbda73487d992497964e0fb155dafd547` | `60dade420c263c8075512292ea3eb58be70748d5` |
| Granja-Milpa | `fix/security` (antes de este cambio local) | `8df71fa8d5f6e02df58dbc737c70c95f83b3b3ef` | `5a8a57fe37fc8297dce6c97575a66e1c45008869` |

El gitlink raíz de backend sigue en `1b6fced`; el de frontend ya apunta a `ddd1b1b`, publicado pero fuera de `main`. Las diferencias locales de checkout de los submódulos no son cambios en esos gitlinks. Véase [el registro de tar](riesgo-residual-tar.md) para los avisos de desarrollo pendientes y no aceptados.

## Orden de integración, cuando esté autorizado

1. Abrir/revisar el PR **GAM-Backend `fix/tests → main`**. Esperar los controles de componente y hacer el merge según la política del repositorio. Después, hacer lo mismo con **GAM-Frontend `fix/security → main`**. No reutilizar el SHA de la rama fuente si el método de merge crea otro commit.
2. En una copia **separada y limpia** de Granja-Milpa, en la rama de entrega que contiene el cambio de despliegue, consultar los dos `main` públicos. Estos comandos no hacen merge ni push:

   ```bash
   # Desde la raíz de la copia de integración.
   set -euo pipefail
   backend=$(git ls-remote --exit-code https://github.com/ProyectoGAM/GAM-Backend.git refs/heads/main | cut -f1)
   frontend=$(git ls-remote --exit-code https://github.com/ProyectoGAM/GAM-Frontend.git refs/heads/main | cut -f1)
   [[ "$backend" =~ ^[a-f0-9]{40}$ && "$frontend" =~ ^[a-f0-9]{40}$ ]]
   git submodule update --init --recursive
   git -C GAM-Backend fetch --no-tags origin refs/heads/main
   git -C GAM-Frontend fetch --no-tags origin refs/heads/main
   test "$(git -C GAM-Backend rev-parse FETCH_HEAD)" = "$backend"
   test "$(git -C GAM-Frontend rev-parse FETCH_HEAD)" = "$frontend"
   # Revisar que estos main incluyan los PR autorizados antes de actualizar.
   git -C GAM-Backend switch --detach "$backend"
   git -C GAM-Frontend switch --detach "$frontend"
   git add -- GAM-Backend GAM-Frontend
   git diff --cached --check
   git diff --cached --submodule=short
   git commit -m 'chore(release): pin merged GAM components'
   git ls-tree HEAD -- GAM-Backend GAM-Frontend
   ```

3. **Solo tras autorizar publicación**, subir/actualizar el PR de Granja-Milpa hacia `main`. Comparar los dos gitlinks mostrados por CI con los SHA anteriores, exigir `SSDLC integración` exitoso y conservar los informes saneados. Merge de Granja-Milpa únicamente tras aprobación. El push a `main` ejecuta la verificación, **no despliega**.
4. Confirmar que el run para el nuevo `main` aprobó y que existe capacidad en la VPS para Buildx/Bake, Trivy, Docker y un checkout temporal. Cuando se autorice desplegar, en Actions elegir **Desplegar GAM → Run workflow → main**. Ese evento repite el gate de integración. En la VPS trabaja bajo el lock existente, en un checkout separado; verifica que los gitlinks estén en los `main` remotos, construye, escanea, sanea evidencia y fija **IDs locales inmutables**. Solo si todo eso y `nginx -t` pasan actualiza el checkout activo e invoca `up --no-build --pull never`. Después compara `.Image` de los contenedores con el manifiesto.
5. Conservar `gam-deployment-*` de Actions; dentro, `deployment.tar.gz` incluye estado, IDs y reportes de Trivy saneados. La misma evidencia queda en `$VPS_DEPLOY_DIR/.security-reports/deploy-<run>-<attempt>.tar.gz`. Un fallo antes de `promote` no toca el árbol activo ni recrea servicios. Un fallo **después** de empezar `up` no implica rollback automático; operación revisa salud y usa su procedimiento de recuperación.

## Lecturas de NetUy y Hetzner

Desde Bash en la raíz local, completar los destinos SSH, las rutas reales `VPS_DEPLOY_DIR` y, si corresponde, los puertos. Elegir la identidad con la configuración SSH del operador; no almacenar credenciales en el repositorio. Estas lecturas no suben archivos ni cambian el servidor:

```bash
printf -v command 'python3 - %q %q' "$NETUY_GAM_DIR" app.huevosdesanjose.uy
ssh -o StrictHostKeyChecking=yes -p "${NETUY_PORT:-22}" "$NETUY_TARGET" "$command" \
  < security/deployment-evidence.py > evidence-netuy.json

printf -v command 'python3 - %q %q' "$HETZNER_GAM_DIR" gam.gyabisito.dev
ssh -o StrictHostKeyChecking=yes -p "${HETZNER_PORT:-22}" "$HETZNER_TARGET" "$command" \
  < security/deployment-evidence.py > evidence-hetzner.json
```

El colector usa el proyecto `gam-prod`. Si un host tiene otro nombre de proyecto o no sirve HTTPS directo en loopback, registrar esa limitación; no atribuirle los resultados de otro host. Comparar SHA y estado, salud y `containers[].id` por servicio con `artifacts/production-images.json` dentro del paquete **de ese host y despliegue**. No inferir igualdad por tag o por el commit de Git.
