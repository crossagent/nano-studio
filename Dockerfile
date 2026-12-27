FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY ops/cloud/requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r /app/requirements.txt \
    && (getent group 1000 >/dev/null || groupadd --gid 1000 render-secrets) \
    && groupadd --system studio && useradd --system --gid studio --groups 1000 --no-create-home studio
COPY mcp/server.py mcp/exchange.py mcp/transport.py /app/mcp/
COPY mcp/planning/__init__.py mcp/planning/bindings.py mcp/planning/registry.py mcp/planning/store.py mcp/planning/models.py mcp/planning/lifecycle.py mcp/planning/config.py mcp/planning/service.py mcp/planning/tools.py mcp/planning/workbench.py /app/mcp/planning/
COPY mcp/planning/app/index.html mcp/planning/app/style.css mcp/planning/app/main.js mcp/planning/app/flow.js mcp/planning/app/tasks.js mcp/planning/app/landing.html mcp/planning/app/landing.css /app/mcp/planning/app/
USER studio
CMD ["python", "-B", "/app/mcp/server.py", "--cloud-run", "--config", "/run/studio/planning.json"]
