from delivery import local, signing_key


def configure_git(server, config):
    from spatial.repository import GitRepository
    from working.provider import Provider
    from working.tools import register
    key = signing_key()
    grant = config.workGrant
    if grant is not None and grant.mode != "work":
        raise ValueError("work grant required")
    root = local(config.root)
    repos = {name: GitRepository(path) for name, path in config.repositories.items()}
    if any(root.is_relative_to(p) or p.is_relative_to(root) for r in repos.values() for p in r.storage_roots):
        raise ValueError("overlapping work root")
    abilities = {grant.ability: grant.abilityLevel} if grant is not None else (config.abilities or {})
    agent = Provider(config.agent, root, repos, None, key, abilities,
                     environment=config.environment, local_git=True, git_grant=grant)
    register(server, agent)
    return agent


def configure(server, config):
    from working.provider import Provider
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
