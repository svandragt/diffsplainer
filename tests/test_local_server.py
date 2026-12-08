import http.client
import json
import sys
import urllib.parse
from types import SimpleNamespace

import pytest

from diffsplainer import context, local, repos, server
from diffsplainer import github as gh

SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}


def send(serve, method, path, body=None, headers=None, length=None):
    """One request; `headers` replace the defaults. Returns the status and the parsed JSON (or text) body.

    A local route gets `repo=<serve.repo_id>` (set by the `local_repo` fixture) unless the path has a `repo` already."""
    if getattr(serve, "repo_id", None) and path.startswith(("/api/local", "/api/review")) and "repo=" not in path:
        path += ("&" if "?" in path else "?") + f"repo={serve.repo_id}"
    conn = http.client.HTTPConnection("127.0.0.1", serve.server_port, timeout=5)
    conn.putrequest(method, path, skip_host="Host" in (headers or {}))
    for k, v in (headers or {}).items():
        conn.putheader(k, v)
    data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
    if length is not None or data is not None:
        conn.putheader("Content-Length", str(len(data) if length is None else length))
    conn.endheaders(data)
    res = conn.getresponse()
    text = res.read().decode()
    conn.close()
    try:
        return res.status, json.loads(text)
    except ValueError:
        return res.status, text


def post(serve, body, length=None, **headers):
    return send(serve, "POST", "/api/review", body, {**SAME_ORIGIN, **headers}, length)


@pytest.fixture
def local_repo(repo, serve):
    serve.repo_id = repos.register(repo.path)
    return repo


def review_file(repo):
    p = repo.path / ".git" / "diffsplainer" / "review.json"
    return json.loads(p.read_text()) if p.exists() else None


def test_api_local_returns_the_commits_the_tagged_chunks_and_the_review(serve, local_repo):
    status, data = send(serve, "GET", "/api/local")
    assert status == 200
    assert [c["sha"] for c in data["local"]["commits"]] == [local_repo.a, local_repo.b]
    assert {c["sha"] for f in data["files"] if f["filename"] == "b.py" for c in f["chunks"]} == {local_repo.b}
    assert data["review"] == {"reviews": [], "approved": [], "entries": []}


def write_file(repo, **data):
    p = repo.path / ".git" / "diffsplainer" / "review.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(data))


def test_api_local_returns_the_repository_name_and_the_agents_summary(serve, local_repo):
    summary = {"title": "Cache feeds", "ticket": "BH-1", "body": "Why."}
    write_file(local_repo, summary=summary)
    status, data = send(serve, "GET", "/api/local")
    assert status == 200
    assert (data["local"]["repo"], data["local"]["summary"]) == ("work", {**summary, "plan": None})


def test_api_local_returns_no_summary_for_a_malformed_one_and_does_not_fail(serve, local_repo):
    write_file(local_repo, summary={"title": ["x"], "ticket": 4, "body": {}})
    status, data = send(serve, "GET", "/api/local")
    assert (status, data["local"]["summary"]) == (200, None)


def test_api_local_returns_the_agents_verdicts_and_drops_malformed_ones(serve, local_repo):
    good = {"note": "Check the cache key.", "verdict": "It includes the head."}
    write_file(local_repo, verdicts=[good, {"note": "No verdict."}, "text"])
    status, data = send(serve, "GET", "/api/local")
    assert (status, data["local"]["verdicts"]) == (200, [good])


def test_api_local_returns_no_verdicts_when_the_agent_wrote_none(serve, local_repo):
    assert send(serve, "GET", "/api/local")[1]["local"]["verdicts"] == []


def test_a_page_write_over_http_keeps_the_agents_summary(serve, local_repo):
    summary = {"title": "Cache feeds", "ticket": None, "body": "Why."}
    write_file(local_repo, summary=summary)
    status, data = post(serve, {"action": "start", "head": local_repo.b})
    assert status == 200 and data["review"]["summary"] == summary
    assert review_file(local_repo)["summary"] == summary


def test_api_local_reports_a_range_that_cannot_be_found(serve, local_repo):
    local_repo.git("switch", "-q", "-c", "feature")
    local_repo.git("remote", "remove", "origin")
    local_repo.git("branch", "-m", "main", "trunk")
    status, data = send(serve, "GET", "/api/local")
    assert status == 500 and "default branch" in data["error"]


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/api/local"),
        ("GET", "/api/local/explain"),
        ("GET", "/api/local/explain-term?text=x"),
        ("GET", "/api/review"),
    ],
)
def test_local_routes_are_404_without_a_repo_even_when_repositories_are_registered(serve, repo, method, path):
    repos.register(repo.path)
    assert send(serve, method, path)[0] == 404


def test_posting_a_review_is_404_without_a_repo(serve, repo):
    repos.register(repo.path)
    assert post(serve, {"action": "start", "head": repo.b})[0] == 404


@pytest.mark.parametrize(
    "repo_id", ["0" * 12, "../x", "..%2Fx", "ABCDEF012345", "abcdef01234", "abcdef0123456", "0" * 12 + "%0A"]
)
def test_an_unknown_or_malformed_repo_id_is_404_on_every_local_route(serve, repo, repo_id):
    repos.register(repo.path)
    for path in ("/api/local", "/api/local/explain", "/api/local/explain-term?text=x"):
        sep = "&" if "?" in path else "?"
        assert send(serve, "GET", f"{path}{sep}repo={repo_id}")[0] == 404
    assert send(serve, "POST", f"/api/review?repo={repo_id}", START, SAME_ORIGIN)[0] == 404
    assert review_file(repo) is None


def test_a_request_cannot_name_a_repository_by_path(serve, repo):
    repos.register(repo.path)
    assert send(serve, "GET", f"/api/local?repo={urllib.parse.quote(str(repo.path))}")[0] == 404


def test_one_server_serves_two_repositories_and_writes_only_to_the_one_named(serve, repo, tmp_path):
    other = tmp_path / "other"
    repo.git("clone", "-q", str(tmp_path / "upstream.git"), str(other), cwd=tmp_path)
    (other / "c.txt").write_text("c\n")
    repo.git("add", "-A", cwd=other)
    repo.git("commit", "-q", "-m", "Other repo commit", cwd=other)
    id_a, id_b = repos.register(repo.path), repos.register(other)
    assert id_a != id_b

    def subjects(repo_id):
        commits = send(serve, "GET", f"/api/local?repo={repo_id}")[1]["local"]["commits"]
        return [c["subject"] for c in commits]

    assert subjects(id_a) == ["Add greeting", "Trim gone.txt and edit b.py"]
    assert subjects(id_b) == ["Other repo commit"]
    status, _ = send(serve, "POST", f"/api/review?repo={id_a}", {**START, "head": repo.b}, SAME_ORIGIN)
    assert status == 200
    assert [r["head"] for r in review_file(repo)["reviews"]] == [repo.b]
    assert not (other / ".git" / "diffsplainer").exists()


def test_the_page_is_served_at_local_and_the_id(serve):
    status, html = send(serve, "GET", "/local/0123456789ab?prs=0")
    assert status == 200 and "<html" in html


def test_a_corrupt_registry_means_no_repositories_and_the_server_answers_404(serve, repo):
    p = repos.file()
    p.parent.mkdir(parents=True)
    p.write_text("{broken")
    assert send(serve, "GET", f"/api/local?repo={'0' * 12}")[0] == 404


def test_get_on_the_review_endpoint_is_405(serve, local_repo):
    assert send(serve, "GET", "/api/review")[0] == 405


def test_the_approve_action_is_gone(serve, local_repo):
    assert post(serve, {"action": "approve", "sha": local_repo.a})[0] == 400
    assert review_file(local_repo) is None


def test_start_with_approve_over_http_records_one_round_and_approves_every_commit(serve, local_repo):
    status, data = post(serve, {"action": "start", "head": local_repo.b, "approve": True})
    assert status == 200 and sorted(data["review"]["approved"]) == sorted([local_repo.a, local_repo.b])
    got = review_file(local_repo)
    assert sorted(got["approved"]) == sorted([local_repo.a, local_repo.b])
    assert [r["head"] for r in got["reviews"]] == [local_repo.b]


def test_start_with_approve_over_http_approves_only_the_commits_up_to_the_head_the_page_sent(serve, local_repo):
    # the page showed the range up to `a`; the agent committed `b` after it loaded
    assert post(serve, {"action": "start", "head": local_repo.a, "approve": True})[0] == 200
    got = review_file(local_repo)
    assert got["approved"] == [local_repo.a]
    assert [r["head"] for r in got["reviews"]] == [local_repo.a]


def test_start_with_approve_and_push_over_http_records_push_on_the_round(serve, local_repo):
    assert post(serve, {"action": "start", "head": local_repo.b, "approve": True, "push": True})[0] == 200
    assert review_file(local_repo)["reviews"][-1]["push"] is True


@pytest.mark.parametrize("extra", [{"push": True}, {"approve": True, "push": "yes"}])
def test_a_bad_push_over_http_is_a_400_and_writes_nothing(serve, local_repo, extra):
    assert post(serve, {"action": "start", "head": local_repo.a})[0] == 200
    before = review_file(local_repo)
    assert post(serve, {"action": "start", "head": local_repo.b, **extra})[0] == 400
    assert review_file(local_repo) == before


def test_start_without_approve_over_http_approves_nothing(serve, local_repo):
    assert post(serve, {"action": "start", "head": local_repo.b})[0] == 200
    assert review_file(local_repo)["approved"] == []


def test_start_with_approve_is_a_400_while_an_entry_is_open_and_writes_nothing_more(serve, local_repo):
    chunk = {"sha": local_repo.a, "file": "a.py", "lines": "1", "diff": "+x", "body": "b"}
    assert post(serve, {"action": "change", **chunk})[0] == 200
    before = review_file(local_repo)
    status, data = post(serve, {"action": "start", "head": local_repo.b, "approve": True})
    assert status == 400 and "open" in data["error"]
    assert review_file(local_repo) == before


def test_request_changes_and_a_comment_over_http_add_entries(serve, local_repo):
    chunk = {"sha": local_repo.a, "file": "a.py", "lines": "11-12", "diff": "+added1\n+added2"}
    assert post(serve, {"action": "change", "body": "Rename it.", **chunk})[0] == 200
    assert post(serve, {"action": "question", "body": "Why?", "quote": "added1", **chunk})[0] == 200
    assert post(serve, {"action": "status", "id": "r1", "status": "resolved"})[0] == 200
    entries = review_file(local_repo)["entries"]
    assert [(e["id"], e["kind"], e["status"], e["quote"], e["sha"]) for e in entries] == [
        ("r1", "change", "resolved", None, local_repo.a),
        ("r2", "question", "open", "added1", local_repo.a),
    ]


def test_a_general_comment_over_http_is_added_with_no_file_and_its_sha_must_be_in_the_range(serve, local_repo):
    general = {"action": "change", "file": "", "lines": "", "diff": "", "body": "Split this up."}
    assert post(serve, {**general, "sha": "f" * 40})[0] == 400
    assert review_file(local_repo) is None
    assert post(serve, {**general, "sha": local_repo.b})[0] == 200
    (got,) = review_file(local_repo)["entries"]
    assert (got["sha"], got["file"], got["lines"], got["diff"], got["body"]) == (
        local_repo.b,
        "",
        "",
        "",
        "Split this up.",
    )


def test_approving_over_http_records_the_head_and_the_next_load_shows_only_new_commits(serve, local_repo):
    assert post(serve, {"action": "start", "head": local_repo.b, "approve": True})[0] == 200
    local_repo.dirty()
    local_repo.git("add", "-A")
    local_repo.git("commit", "-q", "-m", "fixup! Add greeting")
    data = send(serve, "GET", "/api/local")[1]
    assert [c["subject"] for c in data["local"]["commits"]] == ["fixup! Add greeting"]
    assert data["review"]["reviews"][0]["head"] == local_repo.b


def answered_with_replies_only(serve, repo):
    """Every commit approved and a general comment left on the empty range, which is open."""
    assert post(serve, {"action": "start", "head": repo.b, "approve": True})[0] == 200
    assert send(serve, "GET", "/api/local")[1]["local"]["commits"] == []
    general = {"action": "change", "file": "", "lines": "", "diff": "", "body": "Why?", "sha": repo.b}
    assert post(serve, general)[0] == 200


def test_a_round_that_only_sent_comments_keeps_its_commits_and_approving_it_approves_them(serve, local_repo):
    general = {"action": "change", "file": "", "lines": "", "diff": "", "body": "Why?", "sha": local_repo.b}
    assert post(serve, general)[0] == 200
    assert post(serve, {"action": "start", "head": local_repo.b})[0] == 200  # the agent replies and commits nothing
    assert [c["sha"] for c in send(serve, "GET", "/api/local")[1]["local"]["commits"]] == [local_repo.a, local_repo.b]
    assert post(serve, {"action": "status", "id": "r1", "status": "resolved"})[0] == 200
    assert post(serve, {"action": "start", "head": local_repo.b, "approve": True, "push": True})[0] == 200
    got = review_file(local_repo)
    assert got["approved"] == [local_repo.a, local_repo.b]
    assert got["reviews"][-1]["push"] is True


def test_an_empty_range_can_be_ended_at_the_current_head_and_adds_no_approval(serve, local_repo):
    answered_with_replies_only(serve, local_repo)
    assert post(serve, {"action": "status", "id": "r1", "status": "resolved"})[0] == 200
    assert post(serve, {"action": "start", "head": local_repo.b, "approve": True})[0] == 200
    got = review_file(local_repo)
    assert [r["head"] for r in got["reviews"]] == [local_repo.b, local_repo.b]
    assert got["approved"] == [local_repo.a, local_repo.b]  # what the first round approved, and nothing more


def test_an_empty_range_takes_a_general_comment_at_the_current_head_and_no_other_commit(serve, local_repo):
    answered_with_replies_only(serve, local_repo)
    general = {"action": "change", "file": "", "lines": "", "diff": "", "body": "Split this up."}
    assert post(serve, {**general, "sha": local_repo.a})[0] == 400
    assert post(serve, {**general, "sha": local_repo.b})[0] == 200
    assert post(serve, {"action": "start", "head": local_repo.a})[0] == 400
    chunk = {"action": "change", "file": "a.py", "lines": "1", "diff": "+x", "body": "b"}
    assert post(serve, {**chunk, "sha": local_repo.b})[0] == 400  # a chunk entry names a commit of the range
    assert len(review_file(local_repo)["entries"]) == 2  # the two general comments


def test_approving_an_empty_range_is_a_400_while_an_entry_is_open(serve, local_repo):
    answered_with_replies_only(serve, local_repo)
    status, data = post(serve, {"action": "start", "head": local_repo.b, "approve": True})
    assert status == 400 and "open" in data["error"]
    assert len(review_file(local_repo)["reviews"]) == 1


def test_a_commit_outside_the_range_is_a_400_and_writes_nothing(serve, local_repo):
    assert post(serve, {"action": "start", "head": local_repo.base})[0] == 400
    assert post(serve, {"action": "start", "head": "--output=x", "approve": True})[0] == 400
    assert review_file(local_repo) is None


@pytest.mark.parametrize("body", [b"{nope", b"[]", b'"x"', b"\xff\xfe"])
def test_a_body_that_is_not_a_json_object_is_a_400(serve, local_repo, body):
    assert post(serve, body)[0] == 400
    assert review_file(local_repo) is None


START = {"action": "start", "head": "a" * 40}


@pytest.mark.parametrize(
    "headers, status",
    [
        ({"Host": "attacker.example"}, 403),
        ({"Host": "localhost.attacker.example:3000"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Sec-Fetch-Site": "none"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
    ],
)
def test_a_post_that_is_not_from_the_apps_own_page_is_refused_and_writes_nothing(serve, local_repo, headers, status):
    assert post(serve, {**START, "head": local_repo.a}, **headers)[0] == status
    assert review_file(local_repo) is None


@pytest.mark.parametrize(
    "origin", [None, "null", "http://attacker.example", "https://127.0.0.1:{port}", "http://127.0.0.1:{other}"]
)
def test_a_post_without_sec_fetch_site_and_a_foreign_origin_is_refused(serve, local_repo, origin):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin.format(port=serve.server_port, other=serve.server_port + 1)
    assert send(serve, "POST", "/api/review", {**START, "head": local_repo.a}, headers)[0] == 403
    assert review_file(local_repo) is None


@pytest.mark.parametrize("site", ["cross-site", "same-site", "none"])
def test_a_post_from_its_own_origin_marked_as_another_site_is_refused(serve, local_repo, site):
    headers = {
        "Content-Type": "application/json",
        "Sec-Fetch-Site": site,
        "Origin": f"http://127.0.0.1:{serve.server_port}",
    }
    assert send(serve, "POST", "/api/review", {**START, "head": local_repo.a}, headers)[0] == 403
    assert review_file(local_repo) is None


def test_a_post_without_sec_fetch_site_from_its_own_origin_is_saved(serve, local_repo):
    headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{serve.server_port}"}
    assert send(serve, "POST", "/api/review", {**START, "head": local_repo.a}, headers)[0] == 200
    assert review_file(local_repo) is not None


def test_a_post_without_a_content_type_is_refused(serve, local_repo):
    body = {**START, "head": local_repo.a}
    assert send(serve, "POST", "/api/review", body, {"Sec-Fetch-Site": "same-origin"})[0] == 415
    assert review_file(local_repo) is None


def test_a_post_with_a_foreign_host_is_refused_without_a_repo_too(serve):
    assert post(serve, START, Host="attacker.example")[0] == 403


def test_a_post_without_a_length_is_refused(serve, local_repo):
    status, _ = send(serve, "POST", "/api/review", None, SAME_ORIGIN)
    assert status == 411


def test_a_post_over_the_size_cap_is_refused_without_reading_the_body(serve, local_repo):
    assert post(serve, b"", length=server.MAX_REVIEW_BYTES + 1)[0] == 413
    assert review_file(local_repo) is None


def test_a_post_at_the_size_cap_is_read(serve, local_repo):
    pad = "x" * (server.MAX_REVIEW_BYTES - 200)
    body = json.dumps({"action": "change", "sha": local_repo.a, "file": "f", "lines": "1", "diff": pad, "body": "b"})
    assert len(body) <= server.MAX_REVIEW_BYTES
    assert post(serve, body.encode())[0] == 200


def test_a_post_to_another_path_is_404(serve, local_repo):
    assert send(serve, "POST", "/api/local", {}, SAME_ORIGIN)[0] == 404


def test_the_request_cannot_name_a_repository(serve, local_repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    post(serve, {**START, "head": local_repo.a, "repo": str(other), "path": str(other)})
    assert [r["head"] for r in review_file(local_repo)["reviews"]] == [local_repo.a]
    assert list(other.iterdir()) == []


def test_a_review_file_that_is_not_valid_json_is_a_409_and_stays_as_it_is(serve, local_repo):
    p = local_repo.path / ".git" / "diffsplainer"
    p.mkdir()
    (p / "review.json").write_text("{broken")
    status, data = post(serve, {**START, "head": local_repo.a})
    assert status == 409 and "not valid JSON" in data["error"]
    assert (p / "review.json").read_text() == "{broken"
    assert send(serve, "GET", "/api/local")[0] == 500


def test_no_write_endpoint_changes_the_work_tree_the_index_or_any_ref(serve, local_repo):
    local_repo.dirty()
    before = local_repo.state()
    chunk = {"sha": local_repo.a, "file": "a.py", "lines": "1", "diff": "+x", "body": "b"}
    for body in [
        {"action": "change", **chunk},
        {"action": "question", "quote": "x", **chunk},
        {"action": "status", "id": "r1", "status": "resolved"},
        {"action": "status", "id": "r2", "status": "resolved"},
        {"action": "start", "head": local_repo.b, "approve": True},
    ]:
        assert post(serve, body)[0] == 200
    send(serve, "GET", "/api/local")
    assert local_repo.state() == before


@pytest.fixture
def fake_claude(monkeypatch):
    server._explain_cache.clear()
    calls = SimpleNamespace(files=[], overviews=[], overview_files=[])

    def explain_file(ctx, file, cancel=None):
        calls.files.append((ctx, file))
        return {"chunks": [{"id": c["id"], "title": "t", "what": "w", "why": "y"} for c in file["chunks"]]}

    def explain_overview(ctx, files, cancel=None):
        calls.overviews.append(ctx)
        calls.overview_files.append(files)
        return {"summary": "s", "approach": "a", "review_focus": []}

    monkeypatch.setattr(server, "explain_file", explain_file)
    monkeypatch.setattr(server, "explain_overview", explain_overview)
    return calls


def page_range(serve):
    """The base and head the page sends: what `/api/local` reported when it loaded."""
    info = send(serve, "GET", "/api/local")[1]["local"]
    return {"base": info["base"], "head": info["head"]}


def explain_events(serve, query="", **pinned):
    """The stream for the range the page shows, or for `pinned` (`base` and `head`) instead."""
    q = urllib.parse.urlencode({**page_range(serve), **pinned})
    status, text = send(serve, "GET", f"/api/local/explain?{q}&{query.removeprefix('?')}")
    assert status == 200
    blocks = [b.split("\n", 1) for b in text.strip().split("\n\n")]
    return [(e.removeprefix("event: "), json.loads(d.removeprefix("data: "))) for e, d in blocks]


def test_explaining_local_commits_streams_the_chunks_with_the_commit_context(serve, local_repo, fake_claude):
    events = explain_events(serve)
    names = [e for e, _ in events]
    assert names.count("chunk") == 4 and names.count("overview") == 1 and names[-1] == "done"
    assert ("context", {"instructions": ["AGENTS.md"], "related": [], "plan": None}) in events
    ctx, _ = fake_claude.files[0]
    assert ctx["local"]["branch"] == "main"
    assert [c["subject"] for c in ctx["local"]["commits"]] == ["Add greeting", "Trim gone.txt and edit b.py"]
    assert ctx["instructions"] == [{"path": "AGENTS.md", "body": "Project rules.\n"}]


def test_explaining_local_commits_gives_claude_the_summary_and_the_plan_and_tells_the_page_the_plan_name(
    serve, local_repo, fake_claude
):
    summary = {"title": "Cache feeds", "ticket": "BH-1", "body": "Why."}
    write_file(local_repo, summary=summary)
    plan = local_repo.path / ".git" / "approach"
    plan.mkdir()
    (plan / "main.md").write_text("Plan body.")
    events = explain_events(serve)
    assert context_event(events)["plan"] == "main.md"
    assert "Plan body." not in json.dumps(events)  # the page gets the name, not the text
    ctx, _ = fake_claude.files[0]
    assert ctx["local"]["summary"] == {**summary, "plan": None}
    assert ctx["plan"] == {"name": "main.md", "body": "Plan body."}
    assert fake_claude.overviews[0]["plan"] == ctx["plan"]


def test_the_overview_event_carries_the_checks_and_a_cached_stream_replays_them(
    serve, local_repo, fake_claude, monkeypatch
):
    checks = ["Plan item 2 is not in the diff (a.py)."]
    monkeypatch.setattr(
        server,
        "explain_overview",
        lambda ctx, files, cancel=None: {"summary": "s", "approach": "a", "review_focus": [], "checks": checks},
    )
    for _ in range(2):
        overviews = [d for e, d in explain_events(serve) if e == "overview"]
        assert [o["checks"] for o in overviews] == [checks]
    assert len(fake_claude.files) == 4  # the second stream came from the cache


def test_a_plan_named_in_the_summary_is_given_to_claude_and_named_to_the_page_by_its_file_name(
    serve, local_repo, fake_claude, tmp_path
):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "feed-cache.md").write_text("Shared plan.")
    approach = local_repo.path / ".git" / "approach"
    approach.mkdir()
    (approach / "main.md").write_text("Branch plan.")
    write_file(local_repo, summary={"title": "Cache feeds", "plan": str(shared / "feed-cache.md")})
    events = explain_events(serve)
    assert context_event(events)["plan"] == "feed-cache.md"
    assert fake_claude.files[0][0]["plan"] == {"name": "feed-cache.md", "body": "Shared plan."}
    (shared / "feed-cache.md").write_text("Edited plan.")
    explain_events(serve)
    assert len(fake_claude.files) == 4 + 4  # the plan file's text is in the cache key


def test_a_changed_summary_or_plan_gets_new_explanations(serve, local_repo, fake_claude):
    explain_events(serve)
    explain_events(serve)
    assert len(fake_claude.files) == 4  # the same summary and plan: from the cache
    write_file(local_repo, summary={"title": "Cache feeds", "ticket": None, "body": None})
    explain_events(serve)
    assert len(fake_claude.files) == 4 + 4
    explain_events(serve)
    assert len(fake_claude.files) == 4 + 4
    plan = local_repo.path / ".git" / "approach"
    plan.mkdir()
    (plan / "main.md").write_text("First.")
    explain_events(serve)
    assert len(fake_claude.files) == 4 + 4 + 4
    (plan / "main.md").write_text("Second.")
    explain_events(serve)
    assert len(fake_claude.files) == 4 + 4 + 4 + 4


@pytest.fixture
def github(local_repo, monkeypatch):
    """A GitHub origin for the repository, and a fake GitHub that records what it is asked for."""
    local_repo.git("remote", "set-url", "origin", "git@github.com:o/r.git")
    calls = SimpleNamespace(commits=[], fail=False)

    def commits_for_path(owner, repo, path, ref):
        calls.commits.append((owner, repo, path, ref))
        if calls.fail:
            raise gh.GitHubError(404, "Not Found")
        return [{"sha": "c-" + path}]

    pull = {"number": 7, "title": "Earlier work", "html_url": "u", "merged_at": "2024-01-02", "body": "Why."}
    monkeypatch.setattr(gh, "commits_for_path", commits_for_path)
    monkeypatch.setattr(gh, "pulls_for_commit", lambda *_: [pull])
    return calls


def context_event(events):
    return next(p for e, p in events if e == "context")


def test_explaining_local_commits_gives_claude_the_earlier_merged_prs_on_the_changed_files(
    serve, local_repo, fake_claude, github
):
    events = explain_events(serve)
    files = ["a.py", "b.py", "drop.txt", "gone.txt"]
    pr = {"number": 7, "title": "Earlier work", "url": "u", "merged_at": "2024-01-02", "files": files}
    assert context_event(events)["related"] == [pr]  # the page gets no body
    assert fake_claude.files[0][0]["related"] == [{**pr, "body": "Why."}]
    assert sorted(github.commits) == [("o", "r", f, local_repo.base) for f in files]


def test_related_prs_start_at_the_upstream_merge_base_not_at_the_reviewed_head(serve, local_repo, fake_claude, github):
    assert post(serve, {"action": "start", "head": local_repo.b, "approve": True})[0] == 200
    (local_repo.path / "new.txt").write_text("n\n")
    local_repo.commit("fixup! Add greeting")  # the range is now `b..HEAD`, and `b` is not on GitHub
    explain_events(serve)
    assert github.commits == [("o", "r", "new.txt", local_repo.base)]


@pytest.mark.parametrize("origin", ["https://gitlab.com/o/r.git", "/srv/git/r.git"])
def test_local_commits_with_a_non_github_origin_have_no_related_prs_and_ask_github_nothing(
    serve, local_repo, fake_claude, github, origin
):
    local_repo.git("remote", "set-url", "origin", origin)
    assert context_event(explain_events(serve))["related"] == []
    assert github.commits == []


def test_local_commits_without_an_origin_have_no_related_prs_and_ask_github_nothing(
    serve, local_repo, fake_claude, github
):
    local_repo.git("switch", "-q", "-c", "feature")
    local_repo.git("branch", "-f", "main", local_repo.base)  # without an origin the range starts at main
    local_repo.git("remote", "remove", "origin")
    assert context_event(explain_events(serve))["related"] == []
    assert github.commits == []


def test_prs_zero_asks_github_nothing(serve, local_repo, fake_claude, github):
    assert context_event(explain_events(serve, "?prs=0"))["related"] == []
    assert github.commits == []


@pytest.mark.parametrize(
    "query, limit",
    [("", 3), ("?prs=5", 5), ("?prs=99", server.MAX_PRS), ("?prs=-2", 0), ("?prs=x", 3)],
)
def test_the_prs_parameter_sets_the_related_pr_limit_like_it_does_for_a_pr(
    serve, local_repo, fake_claude, github, monkeypatch, query, limit
):
    seen = []
    monkeypatch.setattr(context, "related_pulls", lambda *args: seen.append(args[-1]) or [])
    explain_events(serve, query)
    assert seen == [limit]


def test_a_different_prs_limit_gets_new_explanations(serve, local_repo, fake_claude, github):
    explain_events(serve, "?prs=3")
    explain_events(serve, "?prs=0")
    assert len(fake_claude.files) == 4 + 4
    explain_events(serve, "?prs=0")
    assert len(fake_claude.files) == 4 + 4


def test_a_github_failure_leaves_local_commits_explained_without_related_prs(serve, local_repo, fake_claude, github):
    github.fail = True
    events = explain_events(serve)
    assert context_event(events)["related"] == []
    assert [e for e, _ in events].count("chunk") == 4 and events[-1] == ("done", {})


def test_a_second_explain_of_the_same_base_and_head_is_served_from_the_cache(serve, local_repo, fake_claude):
    def results():  # the stream order varies with the thread timing, and a replay has no progress events
        return sorted(json.dumps(e) for e in explain_events(serve) if e[0] != "status")

    first = results()
    assert results() == first
    assert len(fake_claude.files) == 4


def test_a_new_commit_gets_new_explanations(serve, local_repo, fake_claude):
    explain_events(serve)
    (local_repo.path / "new.txt").write_text("n\n")
    local_repo.commit("More")
    explain_events(serve)
    assert len(fake_claude.files) == 4 + 5  # the first run explained 4 files, the second 5


def stale_ranges(repo):
    """Pairs of `base` and `head` that are not a range of the branch's history, or not shas at all."""
    side = repo.git("commit-tree", "HEAD^{tree}", "-p", repo.base, "-m", "side")  # a commit on no branch
    return [
        {"base": repo.b, "head": repo.a},  # base after head
        {"base": repo.base, "head": side},  # head is not in HEAD's history
        {"base": side, "head": repo.b},  # base is not in head's history
        {"base": repo.base, "head": repo.b[:7]},  # not a full sha
        {"base": "--output=x", "head": repo.b},
    ]


def test_explaining_the_range_the_page_showed_uses_it_and_not_the_newer_head(serve, local_repo, fake_claude):
    # the page showed base..a, and the agent has committed b since
    events = explain_events(serve, base=local_repo.base, head=local_repo.a)
    ctx, _ = fake_claude.files[0]
    assert (ctx["local"]["base"], ctx["local"]["head"]) == (local_repo.base, local_repo.a)
    assert [c["sha"] for c in ctx["local"]["commits"]] == [local_repo.a]
    files = local.changes(local_repo.path, local_repo.base, local_repo.a)[1]
    assert {p["id"] for e, p in events if e == "chunk"} == {c["id"] for f in files for c in f["chunks"]}


def test_explaining_a_range_that_is_no_longer_the_pages_is_an_error_event_that_says_to_reload(
    serve, local_repo, fake_claude
):
    for pinned in stale_ranges(local_repo):
        ((event, payload),) = explain_events(serve, **pinned)
        assert (event, payload["scope"]) == ("error", "fatal") and "Reload" in payload["message"]
    ((event, payload),) = explain_events(serve, base="", head="")
    assert event == "error" and "Reload" in payload["message"]
    assert fake_claude.files == [] and fake_claude.overviews == []


def test_the_pinned_range_gets_the_merge_base_of_its_own_head(serve, local_repo, fake_claude):
    local_repo.git("push", "-q")  # GitHub now has b, so the merge-base of HEAD is b
    explain_events(serve, base=local_repo.base, head=local_repo.a)
    assert fake_claude.files[0][0]["local"]["merge_base"] == local_repo.a


def test_an_empty_range_is_not_explained(serve, local_repo, fake_claude):
    local_repo.git("push", "-q")
    assert explain_events(serve) == [("done", {})]
    assert fake_claude.files == [] and fake_claude.overviews == []


def test_a_range_over_the_line_cap_skips_claude_and_says_why(serve, local_repo, fake_claude, monkeypatch):
    monkeypatch.setattr(server, "MAX_CHANGED_LINES", 3)
    ((event, payload),) = explain_events(serve)
    assert (event, payload["scope"]) == ("error", "limit") and "commits change" in payload["message"]
    assert fake_claude.files == []


def add_generated_files(repo):
    """A lockfile of 500 lines and a file marked `linguist-generated` of 100, committed after the fixture's commits."""
    (repo.path / ".gitattributes").write_text("*.gen linguist-generated\n")
    (repo.path / "package-lock.json").write_text("".join(f'"dep{i}": 1,\n' for i in range(500)))
    (repo.path / "out.gen").write_text("".join(f"g{i}\n" for i in range(100)))
    repo.commit("Add generated files")


def test_generated_files_do_not_count_toward_the_line_cap_and_are_not_explained(
    serve, local_repo, fake_claude, monkeypatch
):
    monkeypatch.setattr(server, "MAX_CHANGED_LINES", 10)  # 9 lines of the other files, 600 generated
    add_generated_files(local_repo)
    events = explain_events(serve)
    assert events[-1] == ("done", {}) and not any(e == "error" for e, _ in events)
    explained = {f["filename"] for _, f in fake_claude.files}
    assert explained == {".gitattributes", "a.py", "b.py", "drop.txt", "gone.txt"}
    ids = {c["id"] for e, c in events if e == "chunk"}
    assert ids and not {i for i in ids if i.startswith(("f5", "f6"))}  # out.gen and package-lock.json sort last
    (overview_files,) = fake_claude.overview_files
    assert {f["filename"] for f in overview_files} == explained


def test_a_skipped_file_does_not_count_toward_the_line_cap_and_is_not_explained(
    serve, local_repo, fake_claude, monkeypatch
):
    monkeypatch.setattr(server, "MAX_CHANGED_LINES", 7)
    assert explain_events(serve)[0][1]["scope"] == "limit"
    events = explain_events(serve, "skip=a.py&skip=b.py")
    assert events[-1] == ("done", {}) and not any(e == "error" for e, _ in events)
    assert {f["filename"] for _, f in fake_claude.files} == {"drop.txt", "gone.txt"}


def test_a_range_of_only_a_lockfile_is_explained_without_any_file_batch(serve, local_repo, fake_claude, monkeypatch):
    local_repo.git("push", "-q")
    monkeypatch.setattr(server, "MAX_CHANGED_LINES", 1)
    (local_repo.path / "uv.lock").write_text("x\n" * 50)
    local_repo.commit("Lock")
    events = explain_events(serve)
    assert events[-1] == ("done", {}) and not any(e == "error" for e, _ in events)
    assert fake_claude.files == []


def test_api_local_marks_generated_files_and_still_lists_their_chunks(serve, local_repo):
    add_generated_files(local_repo)
    _, data = send(serve, "GET", "/api/local")
    files = {f["filename"]: f for f in data["files"]}
    assert files["package-lock.json"]["generated"] and files["out.gen"]["generated"]
    assert files["package-lock.json"]["chunks"] and not files["a.py"]["generated"]


@pytest.fixture
def term(serve, local_repo, monkeypatch):
    server._term_cache.clear()
    calls = []

    def explain_term(ctx, chunk, text, around, cancel=None):
        calls.append(SimpleNamespace(ctx=ctx, chunk=chunk, text=text, around=around))
        return {"meaning": "m", "here": "h"}

    monkeypatch.setattr(server, "explain_term", explain_term)

    def get(**params):
        return send(serve, "GET", "/api/local/explain-term?" + urllib.parse.urlencode({**page_range(serve), **params}))

    return SimpleNamespace(calls=calls, get=get)


def test_a_term_in_local_commits_is_explained_with_the_local_context_and_chunk(term, local_repo, serve):
    chunk = send(serve, "GET", "/api/local")[1]["files"][0]["chunks"][0]
    assert term.get(text="added1", around="Adds a line.", chunk=chunk["id"]) == (200, {"meaning": "m", "here": "h"})
    call = term.calls[0]
    assert (call.chunk["id"], call.text, call.around) == (chunk["id"], "added1", "Adds a line.")
    assert call.ctx["local"]["branch"] == "main" and "pr" not in call.ctx
    assert [c["sha"] for c in call.ctx["local"]["commits"]] == [local_repo.a, local_repo.b]


def test_a_local_term_answer_is_cached_until_the_head_changes(term, local_repo):
    assert term.get(text="t") == term.get(text="t")
    assert len(term.calls) == 1
    (local_repo.path / "new.txt").write_text("n\n")
    local_repo.commit("More")
    term.get(text="t")
    assert len(term.calls) == 2


def test_a_term_of_the_range_the_page_showed_is_explained_in_that_range(term, local_repo):
    chunk = next(
        c
        for f in local.changes(local_repo.path, local_repo.base, local_repo.a)[1]
        if f["filename"] == "b.py"
        for c in f["chunks"]
    )
    pinned = {"base": local_repo.base, "head": local_repo.a}
    assert term.get(text="t", chunk=chunk["id"], **pinned)[0] == 200
    call = term.calls[0]
    assert call.chunk == chunk and "THREE" not in json.dumps(call.chunk)  # b.py as `a` left it, not as `b` edited it
    assert [c["sha"] for c in call.ctx["local"]["commits"]] == [local_repo.a]
    term.get(text="t")
    assert len(term.calls) == 2  # the newer range is another cache entry


def test_a_term_of_a_range_that_is_no_longer_the_pages_is_a_400_without_a_claude_call(term, local_repo, serve):
    for pinned in stale_ranges(local_repo):
        assert term.get(text="t", **pinned)[0] == 400
    assert send(serve, "GET", "/api/local/explain-term?text=t")[0] == 400  # no range at all
    assert not term.calls


def test_a_changed_summary_gets_a_new_term_answer(term, local_repo):
    term.get(text="t")
    term.get(text="t")
    assert len(term.calls) == 1  # the same summary: from the cache
    write_file(local_repo, summary={"title": "Cache feeds", "ticket": None, "body": None})
    term.get(text="t")
    assert len(term.calls) == 2  # the summary is in the term prompt
    term.get(text="t")
    assert len(term.calls) == 2


@pytest.mark.parametrize(
    "params, status",
    [
        ({}, 400),
        ({"text": "x" * 301}, 400),
        ({"text": "t", "around": "x" * 4001}, 400),
        ({"text": "t", "chunk": "nope"}, 404),
    ],
)
def test_a_bad_local_term_request_is_refused_without_a_claude_call(term, params, status):
    assert term.get(**params)[0] == status
    assert not term.calls


def test_a_local_term_request_with_a_foreign_host_is_refused(serve, term):
    assert send(serve, "GET", "/api/local/explain-term?text=t", headers={"Host": "attacker.example"})[0] == 403
    assert not term.calls


@pytest.fixture
def start(monkeypatch):
    """Runs `main()` with the given arguments against a server that does not listen; returns the opened URLs."""
    opened = []

    class FakeServer:
        def __init__(self, *args):
            pass

        def serve_forever(self):
            raise KeyboardInterrupt

    monkeypatch.setattr(server, "ThreadingHTTPServer", FakeServer)
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    monkeypatch.setattr(server, "running_server", lambda: None)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["diffsplainer", *args])
        server.main()
        return opened

    run.opened = opened
    return run


def test_local_flag_registers_the_repository_prints_and_opens_its_page(start, repo, capsys):
    repo_id = repos.id_of(repo.path)
    url = f"http://localhost:{server.PORT}/local/{repo_id}"
    assert start("--local", str(repo.path)) == [url]
    assert repos.load() == {repo_id: str(repo.path)}
    assert capsys.readouterr().out.splitlines()[0] == url  # the skill takes the first http line of the log


def test_local_flag_without_a_path_registers_the_current_directory(start, repo, monkeypatch):
    monkeypatch.chdir(repo.path)
    start("--local")
    assert list(repos.load().values()) == [str(repo.path)]


def test_local_flag_with_a_running_server_opens_the_page_and_starts_no_server(start, repo, monkeypatch, capsys):
    monkeypatch.setattr(server, "running_server", lambda: {"registry": True})
    monkeypatch.setattr(server, "ThreadingHTTPServer", lambda *a: pytest.fail("a second server was started"))
    url = f"http://localhost:{server.PORT}/local/{repos.id_of(repo.path)}"
    assert start("--local", str(repo.path)) == [url]
    assert capsys.readouterr().out == url + "\n"


def test_pr_url_opens_in_the_running_server_without_starting_another(start, monkeypatch):
    monkeypatch.setattr(server, "running_server", lambda: {"registry": True})
    monkeypatch.setattr(server, "ThreadingHTTPServer", lambda *a: pytest.fail("a second server was started"))
    assert start("https://github.com/owner/repo/pull/7") == [f"http://localhost:{server.PORT}/owner/repo/pull/7"]


def test_running_server_returns_the_version_json_for_a_server_on_the_port_and_none_for_a_free_one(serve, monkeypatch):
    monkeypatch.setattr(server, "PORT", serve.server_port)
    assert server.running_server()["registry"] is True
    serve.shutdown()
    serve.server_close()
    assert server.running_server() is None


def test_running_server_is_none_for_another_app_that_answers_404(monkeypatch):
    import http.server
    import threading

    other = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)  # answers 501/404, no JSON
    threading.Thread(target=other.serve_forever, daemon=True).start()
    monkeypatch.setattr(server, "PORT", other.server_port)
    try:
        assert server.running_server() is None
    finally:
        other.shutdown()
        other.server_close()


@pytest.mark.parametrize("args", [("--local",), ("https://github.com/owner/repo/pull/7",)])
def test_an_older_server_on_the_port_makes_main_exit_without_opening_the_browser(start, repo, monkeypatch, args):
    monkeypatch.chdir(repo.path)
    monkeypatch.setattr(server, "running_server", lambda: {"version": "0.2.0", "commit": None})
    with pytest.raises(SystemExit, match=f"An older Diffsplainer runs on port {server.PORT}. Stop it, then run this"):
        start(*args)
    assert not start.opened


def test_losing_the_port_race_to_a_current_server_opens_the_page_instead(start, repo, monkeypatch):
    answers = iter([None, {"registry": True}])
    monkeypatch.setattr(server, "running_server", lambda: next(answers))

    def busy(*a):
        raise OSError("Address already in use")

    monkeypatch.setattr(server, "ThreadingHTTPServer", busy)
    assert start("--local", str(repo.path)) == [f"http://localhost:{server.PORT}/local/{repos.id_of(repo.path)}"]


def test_a_failed_bind_with_no_server_answering_raises(start, monkeypatch):
    def busy(*a):
        raise OSError("Address already in use")

    monkeypatch.setattr(server, "ThreadingHTTPServer", busy)
    with pytest.raises(OSError):
        start()


def test_local_flag_with_a_path_that_is_not_a_repository_exits_with_the_reason(start, tmp_path):
    with pytest.raises(SystemExit, match="not a git repository"):
        start("--local", str(tmp_path))


def test_local_flag_on_a_branch_without_a_base_exits_with_the_reason(start, repo):
    repo.git("switch", "-q", "-c", "feature")
    repo.git("remote", "remove", "origin")
    repo.git("branch", "-m", "main", "trunk")
    with pytest.raises(SystemExit, match="default branch"):
        start("--local", str(repo.path))
    assert repos.load() == {}


def test_a_pr_url_registers_nothing(start):
    assert start("https://github.com/o/r/pull/1") == [f"http://localhost:{server.PORT}/o/r/pull/1"]
    assert repos.load() == {}


def test_a_git_failure_while_checking_the_range_is_a_500_and_writes_nothing(serve, local_repo, tmp_path):
    (tmp_path / "gone").mkdir()
    serve.repo_id = repos.register(tmp_path / "gone")
    status, data = post(serve, {"action": "start", "head": local_repo.a})
    assert (status, "git repository" in data["error"]) == (500, True)
    assert review_file(local_repo) is None


def test_no_open_flag_prints_the_url_and_opens_no_browser(start, repo, capsys):
    url = f"http://localhost:{server.PORT}/local/{repos.id_of(repo.path)}"
    assert start("--local", str(repo.path), "--no-open") == []
    assert capsys.readouterr().out.splitlines()[0] == url


def test_no_open_flag_before_the_path_opens_no_browser_when_a_server_runs(start, repo, monkeypatch):
    monkeypatch.setattr(server, "running_server", lambda: {"registry": True})
    assert start("--local", "--no-open", str(repo.path)) == []
    assert list(repos.load().values()) == [str(repo.path)]
