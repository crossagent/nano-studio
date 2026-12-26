FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY ops/cloud/requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r /app/requirements.txt \
    && groupadd --system studio && useradd --system --gid studio --no-create-home studio
COPY mcp/server.py mcp/exchange.py /app/mcp/
COPY mcp/temporal/__init__.py mcp/temporal/store.py mcp/temporal/models.py mcp/temporal/lifecycle.py mcp/temporal/tools.py mcp/temporal/workbench.py /app/mcp/temporal/
USER studio
ENTRYPOINT ["python", "-B", "/app/mcp/server.py", "--cloud-run", "--config", "/run/studio/planning.json"]
