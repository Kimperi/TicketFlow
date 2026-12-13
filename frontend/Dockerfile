# 1) Construction de l'application (Node)
FROM node:22.23.5-alpine AS construction
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html vite.config.js ./
COPY src ./src
RUN npm run build

# 2) Image finale légère : nginx sert les fichiers statiques.
#    Variante « unprivileged » : nginx tourne sans root (uid 101) et écoute sur 8080.
FROM nginxinc/nginx-unprivileged:1.27.3-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=construction /app/dist /usr/share/nginx/html
EXPOSE 8080
