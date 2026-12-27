FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY ops/cloud/requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r /app/requirements.txt \
    && (getent group 1000 >/dev/null || groupadd --gid 1000 render-secrets) \
    && groupadd --system studio && useradd --system --gid studio --groups 1000 --no-create-home studio
COPY mcp/server.py mcp/exchange.py /app/mcp/
COPY mcp/temporal/__init__.py mcp/temporal/bindings.py mcp/temporal/registry.py mcp/temporal/store.py mcp/temporal/models.py mcp/temporal/lifecycle.py mcp/temporal/tools.py mcp/temporal/workbench.py /app/mcp/temporal/
USER studio
CMD ["python", "-B", "/app/mcp/server.py", "--cloud-run", "--config", "/run/studio/planning.json"]
