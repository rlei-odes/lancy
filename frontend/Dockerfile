# Frontend image: Next.js's standalone server. Builds for linux/arm64 and
# linux/amd64. The cyber theme's fonts (next/font) are fetched from Google
# while building and served by the image afterwards: the build needs internet
# access, the running container does not.
FROM node:24-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:24-slim
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
# The image's unprivileged user (UID 1000).
USER node
EXPOSE 3000
CMD ["node", "server.js"]
