"""Settings read from the environment; nothing secret has a default."""
import os


def Get_Setting(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(f'{name} must be set')
    return value


def Get_DatabaseUrl():
    return Get_Setting('RIGMETRIC_DATABASE_URL', required=True)


def Get_Secret(name):
    """Retrieve a secret from environment variables; returns None if not set."""
    return os.environ.get(name)

