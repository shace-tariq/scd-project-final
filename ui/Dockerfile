# M1 web UI. Build from the repository root: docker build -f ui/Dockerfile -t ui:dev .
FROM node:22.23-alpine AS build
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm test && npm run build

FROM nginxinc/nginx-unprivileged:1.31.0-alpine
USER root
RUN apk upgrade --no-cache
COPY ui/nginx.conf /etc/nginx/conf.d/default.conf
COPY ui/docker-entrypoint.sh /docker-entrypoint.d/40-app-config.sh
COPY --from=build /ui/dist /usr/share/nginx/html
# Strip CRLF in case the repo was checked out on Windows with autocrlf.
RUN sed -i 's/\r$//' /docker-entrypoint.d/40-app-config.sh \
    && chmod +x /docker-entrypoint.d/40-app-config.sh && chown -R 101:101 /usr/share/nginx/html
USER 101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://localhost:8080/healthz || exit 1
