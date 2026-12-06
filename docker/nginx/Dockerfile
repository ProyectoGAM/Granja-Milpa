# syntax=docker/dockerfile:1

FROM frontend AS build

FROM nginx:1.31.10-alpine@sha256:7fc0fb4af7bf006aeb31aea88069976060f8f0a0a86b667126742cc17f4e31ae

RUN apk add --no-cache 'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' 'ssl_client>=1.37.0-r32' \
        'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' \
        'libexpat>=2.11.0-r0' 'libxml2>=2.13.9-r5' 'zlib>=1.4-r0' \
    && rm /etc/nginx/conf.d/default.conf \
    && install -d -m 0700 -o nginx -g nginx /var/lib/nginx/acme \
    && printf '%s\n' 'load_module /usr/lib/nginx/modules/ngx_http_acme_module.so;' > /etc/nginx/modules/gam-acme.conf

ENV NGINX_ENVSUBST_OUTPUT_DIR=/tmp \
    NGINX_ENVSUBST_FILTER="^GAM_(DOMAIN|ACME_DIRECTORY)$"

COPY nginx.conf /etc/nginx/nginx.conf
COPY includes/ /etc/nginx/gam/
COPY prod.conf.template /etc/nginx/templates/gam-prod.conf.template
COPY --from=build /app/www /usr/share/nginx/html

USER 101:101
