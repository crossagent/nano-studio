from delivery import local, signing_key


def configure_git(server, config):
    from spatial.repository import GitRepository
    from working.provider import Provider
    from working.tools import register
    key = signing_key()
    grant = config.workGrant
    if grant.mode != "work":
        raise ValueError("work grant required")
    root = local(config.root)
    repos = {name: GitRepository(local(path)) for name, path in config.repositories.items()}
    if any(root.is_relative_to(r.root) or r.root.is_relative_to(root) for r in repos.values()):
        raise ValueError("overlapping work root")
    agent = Provider(config.agent, root, repos, None, key, {grant.ability: grant.abilityLevel},
                     environment=config.environment, git_grant=grant)
    register(server, agent)
    return agent


def configure(server, config):
    from working.provider import Provider
    from spatial.repository import GitRepository
    from working.tools import register
    key = signing_key()
    root = local(config.root)
    repos = {name: local(path) for name, path in config.repositories.items()}
    if any(root == repo or root in repo.parents or repo in root.parents for repo in repos.values()):
        raise ValueError("workspace and repository roots must be disjoint")
    agent = Provider(config.agent, root, {name: GitRepository(path) for name, path in repos.items()},
                     local(config.blender) if config.blender else None, key, config.abilities,
                     config.readOnly, environment=config.environment,
                     cutlass=local(config.cutlass) if config.cutlass else None)
    register(server, agent)
