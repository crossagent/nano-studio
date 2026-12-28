from delivery import local, signing_key


def configure_working_tools(server, config):
    from spatial.repository import GitRepository
    from working.workspace import Provider
    from working.tools import register
    key = signing_key()
    root = local(config.root)
    repos = {name: GitRepository(path) for name, path in config.repositories.items()}
    if any(root.is_relative_to(p) or p.is_relative_to(root) for r in repos.values() for p in r.storage_roots):
        raise ValueError("overlapping work root")
    agent = Provider(config.agent, root, repos, None, key, config.abilities or {},
                     environment=config.environment, work_spine=True)
    register(server, agent)
    return agent


def configure(server, config):
    from working.workspace import Provider
    from spatial.repository import GitRepository
    from working.tools import register
    key = signing_key()
    root = local(config.root)
    repos = {name: GitRepository(path) for name, path in config.repositories.items()}
    if any(root.is_relative_to(p) or p.is_relative_to(root) for r in repos.values() for p in r.storage_roots):
        raise ValueError("workspace and repository roots must be disjoint")
    agent = Provider(config.agent, root, repos,
                     local(config.blender) if config.blender else None, key, config.abilities,
                     config.readOnly, environment=config.environment,
                     cutlass=local(config.cutlass) if config.cutlass else None)
    register(server, agent)
