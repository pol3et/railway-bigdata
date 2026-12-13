FROM node:24.22.0-bookworm-slim@sha256:91acba91b842bec0bf7ea6f5e09c644c7ccad72c4996ed9616d861d1c7cd60d4
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
ARG RAIL_NPM_REGISTRY=https://registry.npmjs.org/
COPY web/package.json web/package-lock.json ./
RUN npm ci --registry "$RAIL_NPM_REGISTRY" --no-audit --no-fund --cache /var/cache/npm && rm -rf /var/cache/npm
COPY web ./
RUN npm run build
ENV NODE_ENV=production
CMD ["npm", "run", "start", "--", "--hostname", "0.0.0.0"]
