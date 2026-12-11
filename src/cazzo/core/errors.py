class CazzoError(Exception):
    """Erro base do Leafole Cazzo."""


class CazzoLockError(CazzoError):
    """Erro de lock do repositório."""
