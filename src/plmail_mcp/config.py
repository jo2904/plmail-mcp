"""Where the one plMail URL and app password come from.

Order: environment (PLMAIL_URL, PLMAIL_TOKEN or PLMAIL_TOKEN_FILE), then the
config file (PLMAIL_MCP_CONFIG, default ~/.config/plmail-mcp/config.toml).
A value set in the environment wins over the same value in the file.

The file holds a live credential for every mailbox the user has connected to
plMail, so it is refused when anyone but its owner can read it.
"""

from __future__ import annotations

import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ATTACHMENTS = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "plmail-mcp" / "attachments"
DEFAULT_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "plmail-mcp" / "config.toml"


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    url: str
    token: str
    verify_tls: bool = True
    timeout: float = 30.0
    # Tools switched off in the [tools] table (`send_email = false`).
    disabled_tools: frozenset[str] = frozenset()
    # The only folder attachments are saved to and read from.
    attachments_dir: Path = DEFAULT_ATTACHMENTS


def _private(path: Path) -> None:
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{path} is readable by others (mode {stat.filemode(mode)}); run: chmod 600 {path}")


def _read_token_file(path: Path) -> str:
    path = path.expanduser()
    if not path.is_file():
        raise ConfigError(f"token file {path} does not exist")
    _private(path)
    return path.read_text().strip()


def load() -> Config:
    path = Path(os.environ.get("PLMAIL_MCP_CONFIG", DEFAULT_CONFIG)).expanduser()
    data: dict = {}
    if path.is_file():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        if "token" in data:
            _private(path)

    url = os.environ.get("PLMAIL_URL") or data.get("url")
    token = os.environ.get("PLMAIL_TOKEN")
    if not token and os.environ.get("PLMAIL_TOKEN_FILE"):
        token = _read_token_file(Path(os.environ["PLMAIL_TOKEN_FILE"]))
    if not token:
        token = data.get("token")
    if not token and data.get("token_file"):
        token = _read_token_file(Path(data["token_file"]))

    if not url:
        raise ConfigError(f"no plMail URL: set PLMAIL_URL or `url` in {path}")
    if not token:
        raise ConfigError(f"no app password: set PLMAIL_TOKEN or `token` / `token_file` in {path}")
    if not token.startswith("plmail_"):
        raise ConfigError("the token is not a plMail app password (they start with plmail_); create one in Settings → App passwords")

    verify = data.get("verify_tls", True)
    if os.environ.get("PLMAIL_VERIFY_TLS"):
        verify = os.environ["PLMAIL_VERIFY_TLS"].lower() not in ("0", "false", "no")

    tools = data.get("tools", {})
    if not isinstance(tools, dict) or not all(isinstance(v, bool) for v in tools.values()):
        raise ConfigError(f"[tools] in {path} takes tool_name = true/false lines")

    attachments = os.environ.get("PLMAIL_ATTACHMENTS_DIR") or data.get("attachments_dir") or DEFAULT_ATTACHMENTS
    attachments = Path(attachments).expanduser().absolute()
    if path.absolute().is_relative_to(attachments):
        raise ConfigError(f"attachments_dir {attachments} holds the config file; give attachments a folder of their own")

    return Config(
        url=url.rstrip("/"),
        token=token,
        verify_tls=bool(verify),
        timeout=float(data.get("timeout", 30.0)),
        disabled_tools=frozenset(name for name, on in tools.items() if not on),
        attachments_dir=attachments,
    )
