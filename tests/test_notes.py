import json
import subprocess
import sys
from pathlib import Path

import pytest

from diffsplainer import repos, server

SCRIPT = Path(__file__).parent.parent / "skill" / "diffsplainer-review" / "notes.py"


@pytest.fixture
def notes(serve, repo, monkeypatch):
    """Runs notes.py on the page URL of the `repo` fixture, whose server explains with a stand-in for Claude: each chunk
    of the `repo` fixture except the one in drop.txt gets the concern `Check <id>.`, and the overview focuses on two
    things. `overview` replaces the stand-in's overview. Returns the finished process."""
    server._explain_cache.clear()
    id = repos.register(repo.path)

    def explain_file(ctx, file, cancel=None):
        return {
            "chunks": [
                {"id": c["id"], "title": "t", "what": "w", "why": "y", "concern": f"Check {c['id']}."}
                for c in file["chunks"]
                if file["filename"] != "drop.txt"
            ]
        }

    monkeypatch.setattr(server, "explain_file", explain_file)

    def run(overview=None, url=f"http://127.0.0.1:{serve.server_port}/local/{id}"):
        monkeypatch.setattr(
            server,
            "explain_overview",
            overview
            or (lambda ctx, files, cancel=None: {"summary": "s", "approach": "a", "review_focus": ["F1.", "F2."]}),
        )
        return subprocess.run([sys.executable, str(SCRIPT), url], check=False, capture_output=True, text=True)

    return run


def test_it_prints_each_focus_item_and_each_check_note_with_its_file_and_lines(notes):
    done = notes()
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [
        {"note": "F1.", "kind": "focus", "file": None, "lines": None},
        {"note": "F2.", "kind": "focus", "file": None, "lines": None},
        {"note": "Check f0c0.", "kind": "check", "file": "a.py", "lines": "8-12"},
        {"note": "Check f1c0.", "kind": "check", "file": "b.py", "lines": "1-3"},
        {"note": "Check f3c0.", "kind": "check", "file": "gone.txt", "lines": "old 1-3"},
    ]


def test_it_prints_no_focus_items_when_the_overview_has_none(notes):
    done = notes(overview=lambda ctx, files, cancel=None: {"summary": "s", "approach": "a", "review_focus": []})
    assert {n["kind"] for n in json.loads(done.stdout)} == {"check"}


def test_an_error_event_fails_with_its_message_on_stderr_and_nothing_on_stdout(notes):
    def overview(ctx, files, cancel=None):
        raise RuntimeError("Claude Code timed out")

    done = notes(overview=overview)
    assert done.returncode != 0
    assert "Claude Code timed out" in done.stderr
    assert done.stdout == ""


def test_an_unknown_repository_fails_with_the_servers_message(notes, serve):
    done = notes(url=f"http://127.0.0.1:{serve.server_port}/local/{'0' * 12}")
    assert done.returncode != 0
    assert "Unknown repository" in done.stderr


@pytest.mark.parametrize("url", ["http://127.0.0.1:1/local/" + "0" * 12, "http://127.0.0.1:3000/", "not a url"])
def test_an_unreachable_server_or_a_url_that_is_not_a_local_page_fails(notes, url):
    done = notes(url=url)
    assert done.returncode != 0
    assert done.stderr.startswith("notes.py: ") and done.stdout == ""
