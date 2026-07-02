# viewer — one node image, mode branched at runtime (docker-entrypoint.sh):
#   BRAIN_ENV=dev      → vite dev server on 3000 (hot reload via bind mount)
#   BRAIN_ENV=stg|prd  → vite build → vite preview on 3000 (static)
# Same-origin API calls are proxied by vite (server/preview proxy → api:8000).
FROM node:22-alpine
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-fund --no-audit

COPY . .
ENV VITE_API_BASE=""

EXPOSE 3000
CMD ["sh", "./docker-entrypoint.sh"]
