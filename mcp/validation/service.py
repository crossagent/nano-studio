from delivery import local, signing_key


def configure(server, config):
    from spatial.repository import GitRepository
    from validation.tools import register
    key = signing_key()
    repos = {name: GitRepository(local(path)) for name, path in config.repositories.items()}
    register(server, config, repos, key)
