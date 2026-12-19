FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_NO_CACHE=1
WORKDIR /app/semantic-mcp
COPY semantic-mcp/pyproject.toml semantic-mcp/uv.lock ./
COPY semantic-mcp/src/ src/
COPY semantic-mcp/packages/revmoment-ontology/ packages/revmoment-ontology/
RUN python -m pip install --no-cache-dir uv==0.9.26 \
    && uv sync --locked --no-dev --no-editable --python /usr/local/bin/python
ENV PATH="/app/semantic-mcp/.venv/bin:${PATH}"
WORKDIR /app/decision-service
COPY decision-service/ ./
RUN mkdir -p .local /app/semantic-mcp/.screct \
    && python -c "import decision_service.api, semantic_mcp.server; from revmoment_ontology import load_ontology; print(load_ontology().version)"
USER 10001:10001
CMD ["python", "-m", "decision_service", "--environment", "business", "--profiles", ".local/profiles.json"]
