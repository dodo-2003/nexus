# Dockerfile (frontend): builds the static Vite bundle and serves it with nginx.
# Serves: the web UI for docker-compose only (Cloudflare Pages builds from source in the cloud).
# Connects: docker-compose.yml builds this as the `web` service; nginx.conf proxies /api, /v1
# and /proxy to the `api` service so the browser talks to one origin.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG VITE_API_URL=""
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
