FROM node:22-alpine AS build
WORKDIR /app

COPY frontend/package*.json ./
RUN npm ci
COPY frontend/astro.config.mjs frontend/tsconfig.json ./
COPY frontend/src src
COPY frontend/public public
RUN test -s public/geodata/catalogue.json && test -s public/geodata/states.json.gz \
    && npm run build && chmod -R a+rX dist

FROM nginx:alpine
COPY deploy/web.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
