from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except Exception:  # pragma: no cover
    tomllib = None


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    data_dir: str = "./server-data"
    db_path_override: str | None = None
    token_hours: int = 24
    login_rate_limit: int = 10
    login_rate_window_seconds: int = 60

    @classmethod
    def load(cls, path: str | None) -> "ServerConfig":
        cfg = cls()
        if not path:
            return cfg
        p = Path(path)
        if tomllib is None:
            raise RuntimeError("tomllib indisponivel")
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        server = data.get("server", data)
        auth = data.get("auth", {})
        if "host" in server:
            cfg.host = str(server["host"])
        if "port" in server:
            cfg.port = int(server["port"])
        if "data_dir" in server:
            cfg.data_dir = str(server["data_dir"])
        if "db_path" in server:
            cfg.db_path_override = str(server["db_path"])
        if "token_hours" in auth:
            cfg.token_hours = int(auth["token_hours"])
        if "login_rate_limit" in auth:
            cfg.login_rate_limit = int(auth["login_rate_limit"])
        if "login_rate_window_seconds" in auth:
            cfg.login_rate_window_seconds = int(auth["login_rate_window_seconds"])
        return cfg

    def ensure_data_dir(self) -> Path:
        p = Path(self.data_dir).resolve()
        (p / "config").mkdir(parents=True, exist_ok=True)
        (p / "database").mkdir(parents=True, exist_ok=True)
        (p / "repositories").mkdir(parents=True, exist_ok=True)
        (p / "logs").mkdir(parents=True, exist_ok=True)
        return p

    def db_path(self) -> Path:
        if self.db_path_override:
            p = Path(self.db_path_override)
            if not p.is_absolute():
                p = Path(self.data_dir).resolve() / p
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        return self.ensure_data_dir() / "database" / "cazzo_server.db"
