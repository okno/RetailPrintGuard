FROM node:22-alpine AS frontend
WORKDIR /app
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN npm install --global pnpm@10.15.0 && pnpm install --frozen-lockfile
COPY frontend/index.html frontend/tsconfig*.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN pnpm build

FROM nginx:stable-alpine
COPY --from=frontend /app/dist/ /srv/web/
COPY deploy/split/web/nginx.conf.template /etc/nginx/rpg.conf.template
COPY --chmod=0555 deploy/split/web/start.sh /usr/local/bin/rpg-web
USER 101:101
EXPOSE 8443
ENTRYPOINT ["/usr/local/bin/rpg-web"]
