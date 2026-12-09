# Despliegue de desarrollo detrás de Nginx

Desarrollo utiliza volúmenes nuevos; no migra ni elimina los datos del despliegue anterior. Antes de desplegar, detener o desconectar de la red compartida cualquier contenedor anterior que use el alias `gam_web`, para evitar respuestas ambiguas. El despliegue comprueba ese alias y se detiene si otro proyecto ya lo utiliza.

El workflow `Desplegar GAM` permite elegir `development`. El servidor debe tener Docker y Compose con soporte para `!reset`, y el usuario `gam-deploy` debe poder ejecutar Docker y acceder al checkout y sus submódulos. El checkout necesita un remoto `origin` y acceso a GitHub. El workflow actual despliega únicamente el último commit de `main` y aplica el mismo gate de seguridad que producción.

En el environment `development` de GitHub configurar los secretos `VPS_HOST`, `VPS_PORT` (opcional, por defecto 22), `VPS_USER` (`gam-deploy`), `VPS_SSH_KEY` y `VPS_KNOWN_HOSTS`, además de la variable `VPS_DEPLOY_DIR` con la ruta absoluta del checkout dedicado a desarrollo.

En ese checkout crear `.env.development`, partiendo de `.env.example` y usando credenciales y datos exclusivos de desarrollo. Configurar `GAM_DOMAIN=gam.gyabisito.dev`, `APP_URL=https://gam.gyabisito.dev` y `EDGE_NETWORK` con el nombre de la red Docker **existente** a la que está conectado el Nginx frontal. Ajustar también los dominios de sesión y Sanctum a ese host. Mantener el archivo fuera de Git y accesible solo para el usuario de despliegue.

El Compose de desarrollo conecta su Nginx a esa red con el alias `gam_web` y escucha HTTP en el puerto de contenedor 8080. No publica puertos en el servidor: el Nginx frontal conserva 80 y 443 y termina TLS. La red externa debe existir antes del despliegue y el contenedor frontal debe estar conectado a ella; su DNS Docker (`127.0.0.11`) resolverá `gam_web`. La red de datos y los volúmenes de desarrollo tienen su propio proyecto Compose.

La configuración frontal mostrada para `gam.gyabisito.dev` envía correctamente HTTP a `gam_web:8080`, pero `proxy_set_header Connection ""` no habilita WebSocket. Para Reverb hace falta que el frontal reenvíe `Upgrade` y `Connection` apropiadamente en `/app/`, antes de validar funciones en tiempo real. No modificar el proxy frontal sin coordinación con las otras aplicaciones.
