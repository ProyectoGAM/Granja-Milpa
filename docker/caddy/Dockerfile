# syntax=docker/dockerfile:1

FROM frontend AS build

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0

RUN chown -R 10001:10001 /data /config
COPY --from=build /app/www /srv
COPY prod.Caddyfile /etc/caddy/Caddyfile
COPY backend.caddy /etc/caddy/backend.caddy

USER 10001:10001
