"""MCP tool registration entrypoints, grouped by server responsibility."""


def register_all(app, *, present, read_chunk):
    from tools import artifacts, projects, services, tasks

    projects.register(app, present=present)
    tasks.register(app)
    artifacts.register(app, read_chunk=read_chunk)
    services.register(app)
