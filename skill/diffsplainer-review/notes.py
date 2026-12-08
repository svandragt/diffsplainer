#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Print the notes Diffsplainer's explainer wrote for the commits under review, as a JSON list of
{"note", "kind": "check" | "focus", "file", "lines"} (file and lines are null for a focus item).
The argument is the page URL that `diffsplainer --local` prints:
uv run skill/diffsplainer-review/notes.py http://localhost:3000/local/<id>
Exit 1 with a message on stderr when the server fails or the explanation ends in an error."""

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # the server is local: no proxy
API_TIMEOUT_S = 30
# Per read: the server sends a status event as each batch ends, and a Claude call times out at 240 s.
EXPLAIN_TIMEOUT_S = 300


def fail(message):
    sys.exit(f"notes.py: {message}")


def get(url, timeout):
    try:
        return OPENER.open(url, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            reason = json.load(e)["error"]
        except (ValueError, KeyError, TypeError):
            reason = e.reason
        fail(f"{url.partition('?')[0]} answered {e.code}: {reason}")
    except OSError as e:
        fail(f"cannot reach {url.partition('?')[0]}: {e}")


def lines_hint(lines):
    """The line range of a chunk as the page words it: new side when it adds lines, else `old` and the old side."""
    side = "n" if any(line["t"] == "add" for line in lines) else "o"
    nums = [line[side] for line in lines if line[side] is not None]
    span = f"{nums[0]}" if nums[0] == nums[-1] else f"{nums[0]}-{nums[-1]}"
    return span if side == "n" else f"old {span}"


def events(resp):
    """The (event, data) pairs of a Server-Sent Events stream."""
    event = None
    for raw in resp:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("event: "):
            event = line[len("event: ") :]
        elif line.startswith("data: ") and event:
            yield event, json.loads(line[len("data: ") :])
        elif not line:
            event = None


def main():
    if len(sys.argv) != 2 or not (
        m := re.fullmatch(r"/local/([0-9a-f]{12})/?", urllib.parse.urlsplit(sys.argv[1]).path)
    ):
        fail("usage: notes.py <page URL printed by `diffsplainer --local`, ending in /local/<id>>")
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(sys.argv[1]))
    repo = m[1]
    with get(f"{origin}/api/local?{urllib.parse.urlencode({'repo': repo})}", API_TIMEOUT_S) as resp:
        data = json.load(resp)
    where = {c["id"]: (f["filename"], lines_hint(c["lines"])) for f in data["files"] for c in f["chunks"]}
    query = urllib.parse.urlencode({"repo": repo, "base": data["local"]["base"], "head": data["local"]["head"]})
    focus, concerns = [], {}
    with get(f"{origin}/api/local/explain?{query}", EXPLAIN_TIMEOUT_S) as resp:
        for event, d in events(resp):
            if event == "overview":
                focus = [x for x in d.get("review_focus", []) if isinstance(x, str) and x.strip()]
            elif event == "chunk" and d.get("concern"):
                concerns[d["id"]] = d["concern"]
            elif event == "error":
                fail(f"the explanation failed ({d.get('scope')}): {d.get('message')}")
            elif event == "done":
                break
        else:
            fail("the explanation stream ended before its done event")
    notes = [{"note": x, "kind": "focus", "file": None, "lines": None} for x in focus]
    notes += [
        {"note": concerns[i], "kind": "check", "file": f, "lines": ln} for i, (f, ln) in where.items() if i in concerns
    ]
    print(json.dumps(notes, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
