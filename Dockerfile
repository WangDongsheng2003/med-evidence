ARG RUNTIME=dependencies

FROM node:24-bookworm-slim AS ui
WORKDIR /build/web
COPY web/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY web/ ./
COPY med_evidence/capabilities.json /build/med_evidence/capabilities.json
RUN npm run build

FROM python:3.11-slim-bookworm AS dependencies
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
RUN python - <<'PY'
from pathlib import Path
import tomllib
extras = tomllib.loads(Path("pyproject.toml").read_text())["project"]["optional-dependencies"]
Path("/tmp/api.txt").write_text("\n".join(extras["api"]))
PY
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --only-binary=:all: -r /tmp/api.txt "PyMuPDF==1.27.2.3"

FROM dependencies AS inference
RUN sed -i 's|http://deb.debian.org/|https://deb.debian.org/|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=2 -o APT::Update::Error-Mode=any update \
    && apt-get install -y --no-install-recommends libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip download --no-deps --only-binary=:all: \
      --index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
      --dest /tmp/wheels llama-cpp-python==0.3.38 \
    && python -m pip install --only-binary=:all: /tmp/wheels/*.whl \
    && python -c "from llama_cpp import Llama" \
    && rm -rf /tmp/wheels

FROM ${RUNTIME} AS workbench
RUN mkdir /data && chown 10001:10001 /data
COPY med_evidence/*.py ./med_evidence/
COPY med_evidence/capabilities.json ./med_evidence/
COPY examples/manual.pdf ./examples/manual.pdf
COPY deploy/start.py ./
COPY --from=ui /build/med_evidence/_web ./med_evidence/_web
USER 10001:10001
EXPOSE 8000
CMD ["python", "start.py"]
