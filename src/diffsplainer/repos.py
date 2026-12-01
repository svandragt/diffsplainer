"""The repositories `diffsplainer --local` has registered, in one JSON file of `{id: absolute path}`.

The server reads the file on every local request and the browser names a repository only by its id, so a request
cannot reach a path nobody registered. The file may be edited by hand, so `load` ignores whatever it cannot use.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

ID_RE = re.compile(r"[0-9a-f]{12}")


def file() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / "diffsplainer" / "repos.json"


def id_of(repo: Path) -> str:
    return hashlib.sha256(str(repo).encode()).hexdigest()[:12]


def load() -> dict[str, str]:
    """The registry as `{id: path}`; a missing or unreadable file, or one that is not an object, is empty."""
    try:
        data = json.loads(file().read_text(encoding="utf-8"))
    except (OSError, ValueError):  # ValueError: invalid JSON or invalid UTF-8
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def find(repo_id: str) -> Path | None:
    """The path registered under `repo_id`, or None for an id that is malformed or unknown."""
    path = load().get(repo_id) if ID_RE.fullmatch(repo_id) else None
    return Path(path) if path else None


def register(repo: Path) -> str:
    """Add the resolved path `repo` to the registry and return its id."""
    repo_id, entries = id_of(repo), load()
    if entries.get(repo_id) != str(repo):  # shortcut: two first registrations at once can drop one, so register again
        p = file()
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({**entries, repo_id: str(repo)}), encoding="utf-8")
        os.replace(tmp, p)
    return repo_id
