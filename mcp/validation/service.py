from delivery import signing_key


def configure(server, config):
    from spatial.repository import GitRepository
    from validation.tools import register
    key = signing_key()
    repos = {name: GitRepository(path) for name, path in config.repositories.items()}
    register(server, config, repos, key)


def configure_validation_tools(server, config):
    from spatial.repository import GitRepository
    from validation.report import Review, register
    key = signing_key()
    repos = {name: GitRepository(path) for name, path in config.repositories.items()}
    provider = Review(config, repos, key)
    register(server, provider)
    return provider
