from delivery import local, signing_key


def configure(server, config):
    from spatial.repository import GitRepository
    from validation.tools import register
    key = signing_key()
    repos = {name: GitRepository(local(path)) for name, path in config.repositories.items()}
    register(server, config, repos, key)


def configure_report(server, config):
    from spatial.repository import GitRepository
    from validation.report import Review, register
    key = None if config.stage and config.stage.runtime and config.stage.runtime.purpose == "capture" else signing_key()
    repos = {name: GitRepository(local(path)) for name, path in config.repositories.items()}
    provider = Review(config, repos, key)
    register(server, provider)
    return provider
