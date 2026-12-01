import hashlib
import json
import multiprocessing
import os
import stat
from pathlib import Path

import pytest

from diffsplainer import repos


def test_the_registry_is_in_the_xdg_state_directory_or_under_the_home_by_default(tmp_path, monkeypatch):
    assert repos.file() == tmp_path / "state" / "diffsplainer" / "repos.json"
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert repos.file() == tmp_path / "home" / ".local" / "state" / "diffsplainer" / "repos.json"


def test_register_stores_the_path_under_the_first_12_hex_chars_of_its_sha256_in_a_private_directory(tmp_path):
    path = tmp_path / "work"
    repo_id = repos.register(path)
    assert repo_id == hashlib.sha256(str(path).encode()).hexdigest()[:12]
    assert json.loads(repos.file().read_text()) == {repo_id: str(path)}
    assert stat.S_IMODE(repos.file().parent.stat().st_mode) == 0o700
    assert repos.find(repo_id) == path


def test_registering_the_same_path_twice_keeps_one_entry_and_other_repositories(tmp_path):
    first, second = repos.register(tmp_path / "a"), repos.register(tmp_path / "b")
    assert repos.register(tmp_path / "a") == first
    assert repos.load() == {first: str(tmp_path / "a"), second: str(tmp_path / "b")}
    assert sorted(p.name for p in repos.file().parent.iterdir()) == [
        "repos.json",
        "repos.json.lock",
    ]  # no temporary file


@pytest.mark.parametrize("content", ["{broken", "[]", '"x"', "null", "\xff"])
def test_a_registry_that_is_not_an_object_is_treated_as_empty_and_the_next_register_replaces_it(tmp_path, content):
    repos.file().parent.mkdir(parents=True)
    repos.file().write_bytes(content.encode("latin-1"))
    assert repos.load() == {}
    repo_id = repos.register(tmp_path / "a")
    assert repos.load() == {repo_id: str(tmp_path / "a")}


def test_entries_that_are_not_strings_are_ignored():
    repos.file().parent.mkdir(parents=True)
    repos.file().write_text(json.dumps({"0" * 12: "/x", "1" * 12: 5, "2" * 12: None, "3" * 12: ["/y"]}))
    assert repos.load() == {"0" * 12: "/x"}
    assert repos.find("1" * 12) is None


def test_a_missing_registry_has_no_repositories():
    assert repos.load() == {}
    assert repos.find("0" * 12) is None


def test_find_checks_the_id_before_the_lookup(tmp_path):
    repo_id = repos.register(tmp_path)
    assert repos.find(repo_id) == tmp_path
    for bad in ("", repo_id.upper(), repo_id[:-1], repo_id + "0", repo_id + "\n", "../x", str(tmp_path)):
        assert repos.find(bad) is None


def _register_many(args):
    state, names = args
    os.environ["XDG_STATE_HOME"] = state
    for name in names:
        repos.register(Path("/r") / name)


def test_concurrent_registrations_all_survive(tmp_path):
    state = str(tmp_path / "state")
    jobs = [(state, [f"p{i}-{n}" for n in range(20)]) for i in range(2)]
    with multiprocessing.get_context("spawn").Pool(2) as pool:
        pool.map(_register_many, jobs)
    assert len(repos.load()) == 40


def test_register_makes_the_directory_0700_and_the_file_0600(tmp_path):
    repos.file().parent.mkdir(mode=0o755, parents=True)
    os.chmod(repos.file().parent, 0o755)
    repos.register(tmp_path / "a")
    assert stat.S_IMODE(repos.file().parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(repos.file().stat().st_mode) == 0o600
