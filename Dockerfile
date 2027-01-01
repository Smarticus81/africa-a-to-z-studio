FROM node:22-bookworm-slim AS ui
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts ./
COPY public public
COPY src src
RUN npm run build

FROM scratch AS application
COPY studio /studio
COPY fixtures /fixtures
COPY public/fonts /public/fonts
COPY run.py /run.py
COPY --from=ui /app/dist /dist

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STUDIO_DATA=/data/studio STUDIO_REQUIRE_LOGIN=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg chromium fonts-dejavu-core tini && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=application / /app/
ENTRYPOINT ["/usr/bin/tini","--"]
CMD ["python","run.py","--host","0.0.0.0"]
