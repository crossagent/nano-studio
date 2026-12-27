from delivery import local, signing_key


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
