# GAM

Repositorio principal de GAM.

Este repositorio actúa como **orquestador del proyecto** y utiliza Git Submodules para mantener separados:

* `GAM-Backend`
* `GAM-Frontend`

Cada submódulo es un repositorio Git independiente, con su propio historial y ramas. El despliegue se realiza desde el repositorio raíz.

Swagger UI en desarrollo está disponible en http://localhost:8080/docs/.

## Estructura

```text
GAM/
├── GAM-Backend/
├── GAM-Frontend/
├── compose.dev.yaml
├── compose.prod.yaml
├── .gitmodules
└── readme.md
```

El repositorio raíz fija el commit de cada submódulo y contiene los Compose del sistema completo. Los archivos de cada componente aportan sus servicios y permiten ejecutar sus pruebas por separado.

---

## Clonar el proyecto

La forma recomendada es:

```bash
git clone --recurse-submodules https://github.com/ProyectoGAM/Granja-Milpa.git
cd Granja-Milpa
```

Esto descarga automáticamente:

```text
GAM
├── GAM-Backend
└── GAM-Frontend
```

Si el repositorio ya fue clonado sin `--recurse-submodules`:

```bash
git submodule update --init --recursive
```

---

## Ver estado de los submódulos

```bash
git submodule status
```

También puede utilizarse:

```bash
git status
```

El repositorio principal detectará cuando alguno de los submódulos apunta a un commit diferente.

---

## Trabajar en Backend

Entrar al submódulo:

```bash
cd GAM-Backend
```

Actualizar la rama:

```bash
git switch main
git pull
```

Trabajar normalmente:

```bash
git add .
git commit -m "feat: add feature"
git push
```

### Datos de prueba locales

Con `APP_ENV=local`, el backend carga datos ficticios coherentes mediante sus seeders para facilitar las pruebas. Para reconstruir la base local:

```bash
docker compose -f compose.dev.yaml exec api php artisan migrate:fresh --seed --force
```

Cada módulo nuevo debe incluir su seeder de datos demo y registrarlo en el seeder local correspondiente, para que sus datos estén disponibles automáticamente en el ambiente local.

Luego volver al repositorio principal:

```bash
cd ..
```

Git mostrará algo similar a:

```text
modified: GAM-Backend (new commits)
```

Actualizar la referencia:

```bash
git add GAM-Backend
git commit -m "chore: update backend submodule"
git push
```

---

## Trabajar en Frontend

Entrar al submódulo:

```bash
cd GAM-Frontend
```

Actualizar:

```bash
git switch main
git pull
```

Trabajar normalmente:

```bash
git add .
git commit -m "feat: add feature"
git push
```

Volver al repositorio principal:

```bash
cd ..
```

Actualizar la referencia del submódulo:

```bash
git add GAM-Frontend
git commit -m "chore: update frontend submodule"
git push
```

---

## Actualizar todos los submódulos

Para traer los últimos commits configurados por los repositorios:

```bash
git submodule update --init --recursive
```

Para actualizar los submódulos siguiendo sus ramas remotas:

```bash
git submodule update --remote --recursive
```

Después revisar:

```bash
git status
```

Si cambiaron las referencias:

```bash
git add GAM-Backend GAM-Frontend
git commit -m "chore: update submodules"
git push
```

---

## Traer cambios del repositorio principal

Cuando otra persona actualice las referencias de los submódulos:

```bash
git pull
git submodule update --init --recursive
```

Es importante ejecutar ambos comandos.

`git pull` actualiza el repositorio principal.

`git submodule update` coloca cada submódulo exactamente en el commit registrado por GAM.

---

## Detached HEAD

Al ejecutar:

```bash
git submodule update
```

Git puede dejar un submódulo en estado:

```text
HEAD detached at ...
```

Esto es normal.

Antes de desarrollar dentro del submódulo, cambiar explícitamente a la rama correspondiente:

```bash
cd GAM-Backend
git switch main
```

o:

```bash
cd GAM-Frontend
git switch main
```

Nunca desarrollar directamente sobre un `detached HEAD`.

---

## Flujo recomendado

### 1. Actualizar GAM

```bash
git pull
git submodule update --init --recursive
```

### 2. Entrar al proyecto correspondiente

```bash
cd GAM-Backend
```

o:

```bash
cd GAM-Frontend
```

### 3. Cambiar a la rama de trabajo

```bash
git switch main
git pull
```

o crear una feature branch:

```bash
git switch -c feature/nueva-funcionalidad
```

### 4. Desarrollar y publicar

```bash
git add .
git commit -m "feat: nueva funcionalidad"
git push
```

### 5. Actualizar GAM

```bash
cd ..

git add GAM-Backend GAM-Frontend
git commit -m "chore: update submodules"
git push
```

---

## Desarrollo con Docker

Desde el repositorio raíz, levantá el stack completo:

```bash
docker compose -f compose.dev.yaml up --build --remove-orphans
```

Nginx sirve la web con recarga en caliente en `http://localhost:4200`, junto con la API y las notificaciones en el mismo origen. El acceso directo a la API y Swagger sigue disponible en `http://localhost:8080`. `FRONTEND_DEV_PORT` y `API_PORT` permiten elegir los puertos locales. El nombre del proyecto y los volúmenes de desarrollo se conservan para reutilizar los datos existentes.

Para detenerlo:

```bash
docker compose -f compose.dev.yaml down
```

Solo para reiniciar el entorno desde cero, eliminando también los volúmenes:

```bash
docker compose -f compose.dev.yaml down -v
```

Este comando borra los datos locales de PostgreSQL y los demás volúmenes del
stack. Para detener la aplicación y conservar los datos, usá `down` sin `-v`.

---

## Producción con Docker

Cloná Granja-Milpa con sus submódulos en la VPS. Copiá `.env.example` a `.env.production`, completá los secretos y configurá el dominio definitivo. El DNS debe apuntar a la VPS y los puertos 80 y 443 deben llegar a Nginx para el desafío ACME y HTTPS. Conservá `DEMO_DB_RESET_ENABLED=false` en la base productiva.

Desplegá desde el repositorio raíz con los submódulos en las revisiones fijadas por el release:

```bash
git submodule update --init --recursive
export RELEASE_SHA="$(git rev-parse HEAD)"
docker compose --env-file .env.production -f compose.prod.yaml up -d --build --wait --remove-orphans
```

Nginx sirve el build de Angular, reenvía la API y Sanctum a PHP-FPM y conecta los WebSockets con Reverb. El módulo ACME solicita y renueva el certificado con Let's Encrypt y guarda su estado en `nginx-acme-data`. En el primer arranque, Compose espera hasta que el certificado del dominio sea válido y la API responda. PostgreSQL, Redis y el almacenamiento de Laravel usan los volúmenes del proyecto `gam-prod`.

El HTML de Angular se revalida al recargar. Los archivos versionados tienen caché de navegador y las rutas de API y Sanctum envían `no-store`.

Al actualizar desde Caddy, `--remove-orphans` libera sus puertos para Nginx. Si falla la transición, volvé al commit desplegado anteriormente y repetí el comando de despliegue con ese `RELEASE_SHA`. Los volúmenes anteriores de Caddy permiten recuperar el certificado al volver a esa revisión.

En una base recién creada, completá `ADMIN_PASSWORD` y ejecutá `docker compose --env-file .env.production -f compose.prod.yaml exec api php artisan db:seed --force --no-interaction` para cargar los datos iniciales.

Tras el arranque, comprobá `/healthz` y `/api/v1/health` en el dominio HTTPS, iniciá sesión y verificá que Reverb conecte. Para migrar una instalación anterior, liberá los puertos públicos del proxy anterior durante el cambio y reutilizá los volúmenes de `gam-prod`. Conservá los respaldos de la base y el almacenamiento antes de actualizar la revisión.

Para desplegar desde GitHub Actions, configurá el entorno `production` **en el repositorio raíz** con los secretos `VPS_HOST`, `VPS_PORT`, `VPS_USER`, `VPS_SSH_KEY` y `VPS_KNOWN_HOSTS`. Definí `VPS_DEPLOY_DIR` como la ruta absoluta al clon de Granja-Milpa en la VPS. Cada push a `main` ejecuta la suite de seguridad completa y, si pasa, despliega ese commit raíz y sus submódulos exactos. También podés ejecutar **Desplegar GAM** manualmente desde `main`. Los despliegues se serializan en la VPS, fuerzan `DEMO_DB_RESET_ENABLED=false` y no ejecutan reseteos ni seeders. Si `main` ya avanzó antes del despliegue, la ejecución anterior se detiene.

---

## Comandos útiles

Ver submódulos:

```bash
git submodule status
```

Inicializar submódulos:

```bash
git submodule update --init --recursive
```

Actualizar desde los remotos:

```bash
git submodule update --remote --recursive
```

Ejecutar un comando en todos los submódulos:

```bash
git submodule foreach git status
```

Actualizar todas las ramas `main`:

```bash
git submodule foreach "git switch main && git pull"
```

Ver URLs configuradas:

```bash
git config --file .gitmodules --get-regexp path
git config --file .gitmodules --get-regexp url
```

---

## Regla importante

Los cambios deben commitearse primero dentro del submódulo.

Incorrecto:

```text
Modificar GAM-Frontend
↓
Commit únicamente en GAM
```

Correcto:

```text
Modificar GAM-Frontend
↓
Commit + push en GAM-Frontend
↓
Volver a GAM
↓
Commit de la nueva referencia del submódulo
↓
Push de GAM
```

El repositorio principal nunca contiene directamente el código fuente de Backend o Frontend.

Solamente registra el commit exacto que debe utilizar de cada uno.

---

## Resumen

Para empezar a trabajar:

```bash
git pull
git submodule update --init --recursive
```

Para desarrollar:

```bash
cd GAM-Backend
# o GAM-Frontend

git switch main
git pull
```

Después del trabajo:

```bash
git add .
git commit -m "feat: ..."
git push

cd ..

git add GAM-Backend GAM-Frontend
git commit -m "chore: update submodules"
git push
```

Esta separación permite mantener Backend y Frontend como proyectos independientes mientras GAM funciona como repositorio principal de integración y desarrollo.

## Seguridad

La [suite SSDLC](security/README.md) documenta cómo ejecutar los controles de seguridad en Docker. El [registro de riesgos](docs/seguridad-gam.md) vincula los controles con su evidencia.
