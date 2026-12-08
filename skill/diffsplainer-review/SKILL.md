---
name: diffsplainer-review
description: Start Diffsplainer so a person can review your unpushed commits, then answer the comments they leave. Use when you have listed unpushed commits for the person's review, when asked to address Diffsplainer review comments, or when the repo's diffsplainer/review.json has open entries.
---

# Answer Diffsplainer review comments

A person reviews your unpushed commits with `diffsplainer --local`. They request changes on a chunk, ask a question about selected text or write a general comment, then send the comments to you or approve all the commits. Diffsplainer writes these to a JSON file in the repo's git directory. You start Diffsplainer for the person, answer each open entry with a fixup commit or a reply, then wait for the next review.

## Find the review file

The file is `$(git rev-parse --git-dir)/diffsplainer/review.json`. Use `git rev-parse`, not a literal `.git/`, because in a linked worktree `.git` is a file.

If the file does not exist, there are no comments.

## Format

```json
{
  "reviews": [{"head": "<sha>", "at": "<ISO time>", "push": true}],
  "approved": ["<commit sha>"],
  "summary": {"title": "<what the commits do>", "ticket": "<key or URL, or null>", "body": "<the goal and the approach>", "plan": "<absolute path to the plan, or null>"},
  "verdicts": [{"note": "<the note's text, exactly>", "verdict": "<what you checked and found>"}],
  "entries": [
    {
      "id": "r1",
      "kind": "change",
      "status": "open",
      "sha": "<commit sha>",
      "file": "src/x.py",
      "lines": "40-52",
      "diff": "<chunk diff>",
      "quote": null,
      "body": "<the person's comment>",
      "reply": null,
      "created": "<ISO time>"
    }
  ]
}
```

- `kind` is `change` (a change request) or `question`. A question has the selected text in `quote`.
- `status` is `open` or `resolved`.
- `sha` is the commit the entry is about.
- An entry with an empty `file` (and an empty `lines` and `diff`) is a general comment on the work as a whole, not on one chunk. Its `sha` is the newest commit of the range at that time, not the commit the comment concerns.
- `lines` is a hint that goes out of date after the first fixup. Find the place by matching `diff`.
- `reply` is `null` until you answer.
- `summary` is yours, and it is optional. The page shows it at the top, and Claude reads it as the description of the work. Each field is a string or `null`.
- `summary.plan` is optional: the absolute path to the plan, a `.md` file, when the plan is not `approach/<branch>.md` in this repo's git directory (a plan shared with another repo, for example). Diffsplainer reads it before `approach/<branch>.md`, and uses the branch file when `plan` is not an existing, readable `.md` file. It counts only next to a `title`, `ticket` or `body`.
- `verdicts` is yours, and it is optional. Each item answers one note of the explainer: `note` is the text of a Check note or a Review focus item exactly as `notes.py` prints it, and `verdict` is one or two sentences on what you checked and found. The page shows each verdict under the note with the same text, marked "Agent", and shows nothing under a note without one. A verdict never opens an entry, so it never blocks approval. A new explanation (a new commit, or a change to `summary` or the plan) has new notes, so your verdicts for the old ones no longer show.
- `reviews` lists the HEAD of each review round. `approved` lists approved commits. Diffsplainer fills it only when the person clicks "Approve" or "Approve and push", which adds every commit of that round at once and is possible only when no entry is open.
- `push` is `true` on a round the person ended with "Approve and push", and is absent on every other round. It allows you to push that round's head once the checks in "Push after approval" pass.

## Protocol

1. Read the file. The entries to answer have `status` `open` and `reply` `null`.
2. For a `change` entry, make the change and commit it with `git commit --fixup <sha>`, using the entry's `sha`. For a general comment, use the commit you judge the change belongs to, which is not necessarily the entry's `sha`. Run the tests first. Set `reply` to one or two sentences on what you changed. If you decide not to change it, make no commit and say why in the reply.
3. For a `question` entry, set `reply` to the answer.
4. Read the file again just before writing, because Diffsplainer may have added an entry or changed a status in the meantime. Change only `reply` on the entries you answered.
5. Write the whole file to a temporary file in the same directory, then rename it over `review.json`.
6. List the commits the page shows with `git log --oneline <newest approved commit>..HEAD` (from the merge-base with the upstream when nothing is approved), and wait for the next review. The page shows them when the person reloads it.

## Start the review

When you list your unpushed commits for the person's review, record the review count, write the summary, start Diffsplainer yourself in the background, check the explainer's notes, start the wait below, then end your turn with a link to the page. Do not ask the person to start Diffsplainer, and do not wait for them to say they have reviewed.

Before you write the summary or start the server, record how many items `reviews` has. The wait below compares against this number, so a round that the person ends before the wait starts is not missed:

```sh
gd="$(git rev-parse --absolute-git-dir)"; mkdir -p "$gd/diffsplainer"
python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1])).get("reviews", [])))' "$gd/diffsplainer/review.json" >"$gd/diffsplainer/reviews.seen" 2>/dev/null || echo 0 >"$gd/diffsplainer/reviews.seen"
```

Then write `summary` into the review file, so the page and Claude say what the work is for:

- `title` is what the commits do, worded as a PR title.
- `ticket` is the ticket or issue key or URL, or `null`.
- `body` is two to five sentences: the goal, the approach, and anything the reviewer should check.
- `plan` is the absolute path to the plan when it is not `approach/<branch>.md` in this repo's git directory, else leave it out.

Write it like a reply: read the file, change only `summary`, write a temporary file in the same directory and rename it over `review.json`. If the file does not exist, create the `diffsplainer` directory in the git directory and the file as `{"reviews":[],"approved":[],"entries":[],"summary":{...}}`. Update the summary when a later round changes the scope. Claude also reads the plan for the branch: the file `plan` names, else `approach/<branch>.md` in the git directory, when there is one. The person sees the summary checked against the plan and the diff, so write what the commits do, not what you intended.

Then check that the plan exists: the file `plan` names, else `approach/<branch>.md`, else `approach/<ticket key>.md` when the branch name starts with a ticket key such as `BH-740` or `1234`. If none of these is an existing file, tell the person "No plan found; looked at <the paths you checked>" and start the review anyway. Not every branch has a plan. A symlink in `approach/` to a file outside it does not count, so for a plan in another repo set `plan`.

```sh
gd="$(git rev-parse --absolute-git-dir)"; mkdir -p "$gd/diffsplainer"
if command -v diffsplainer >/dev/null; then app=diffsplainer; else app="uvx diffsplainer"; fi
# up reads PORT, not an argument: Claude Code replaces positional parameters in a skill.
up() { curl -sf --max-time 1 -o /dev/null "http://localhost:${PORT:-3000}/api/version"; }
nohup $app --local --no-open >"$gd/diffsplainer/server.log" 2>&1 &
pid=$!
for _ in $(seq 40); do # up to 20 s: the first uvx run installs the package
  url="$(grep -a -m1 -o 'http://[^ ]*' "$gd/diffsplainer/server.log")"
  [ -n "$url" ] && up && { echo "$url"; break; }
  kill -0 $pid 2>/dev/null || break # the process exited without a working server
  sleep 0.5
done
```

`--no-open` stops the app from opening a browser tab, so the page does not appear without context. `--local` registers this repository with the Diffsplainer server that already answers on the port, prints the page's URL and exits. When no server answers, the process becomes the server and stays running. Either way the person gets one URL for this repository. After upgrading Diffsplainer, restart the central server (for example `systemctl --user restart diffsplainer`), because `--local` refuses an older server. If the loop prints no URL, show the person the end of `server.log`, and do not start the wait.

Then check the notes the explainer wrote for these commits, before you hand over the link. The explainer runs without tools, so its Check notes (one per chunk) and Review focus items are questions it cannot answer, and you can. Check them only when the review starts, not after later rounds, because each check takes minutes:

1. Run `uv run <this skill's directory>/notes.py <URL>`, with the URL the loop printed. It waits for the explanation, which took 3 minutes for one commit of 300 changed lines, and prints a JSON list of `{"note", "kind", "file", "lines"}`. `kind` is `check` or `focus`, and `file` and `lines` are `null` for a focus item. Give the command a 10-minute timeout, or run it in the background and wait for it: a shell timeout kills the run, and the server then caches nothing. If it fails, hand over the link without verdicts and say so.
2. Check each note with your tools: read the code, search it, run the tests. Decide whether the note holds.
3. If a note shows a real problem, fix it with a fixup commit, running the tests first. Then add the fixed problem to `summary.body`, and only after that run `notes.py` once more, because a change to `summary` or the plan gives new explanations, and verdicts written for an earlier run would not match their notes. The new head gives new notes: check them too. This is the one extra pass. If it shows another problem, do not fix it, because a fix would need a third run: say it in that note's verdict.
4. Write `verdicts` for the notes of the last run only, one item per note you checked, with `note` copied exactly. The page matches a verdict by text alone, so when two notes have the same text, write one verdict that answers both and names each file. Write it like the summary: read the file, change only `verdicts`, write a temporary file in the same directory and rename it over `review.json`.

Tell the person what is ready and give the URL as a Markdown link, which is a button they click to open the page. Say which repository and branch it is for and how many commits it shows, for example: "Review of `<branch>` in `<repo>`, N commits: [Open Diffsplainer](<URL>)". If you fixed a problem, say which. Send this message as your last message of the turn, after you start the wait.

Leave the server running when the person approves: it also serves other repositories and PR reviews.

## Wait for the next review

The person ends a round with "Send N comments to agent", "Approve" or "Approve and push", and Diffsplainer then adds an item to `reviews`. Nothing else tells you, so watch the file instead of waiting for the person to tell you. The same wait applies before the first review.

Wait with your harness's background wait, so you use nothing while you wait; in Claude Code, that is the Monitor tool. Run this, which returns when `reviews` has more items than the number in `reviews.seen`, the number you recorded before you started the server. It writes the new count there, so a round that the person ends while you answer is not missed by the next wait:

```sh
gd="$(git rev-parse --absolute-git-dir)"; f="$gd/diffsplainer/review.json"
count() { python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1])).get("reviews", [])))' "$f" 2>/dev/null || echo -1; }
n=$(cat "$gd/diffsplainer/reviews.seen" 2>/dev/null)
case $n in ''|*[!0-9]*) n=-2;; esac # a lost count returns at once, so you read the file again
until c=$(count); [ "$c" -ge 0 ] && [ "$c" -gt "$n" ]; do sleep 20; done
echo "$c" >"$gd/diffsplainer/reviews.seen"; echo ended
```

A file that is missing or mid-write counts as -1, so the wait continues. Comments the person adds before they end the round are part of that round: answer them after the wait returns, not as they appear.

A session with a background task running shows as busy, so the person cannot see that it waits for them. Mark the wait where the harness allows it. In T3 Code, read this thread's title (`t3_thread_list` with `allProjects` and `statuses` `["running"]`: the row whose `threadId` is `currentThreadId`), then rename it with `t3_thread_update` to `⏳ Review: <title>`, and keep the old title in `$gd/diffsplainer/title.orig`. Rename it back, and delete `title.orig`, when the wait returns or you stop waiting. If `title.orig` exists when you start a wait, a marker from an earlier wait is still set: restore that title first.

When the wait returns, check for approval first. The round's commits are `git log --format=%H <newest approved commit>..<newest reviews[].head>`, or from the merge-base with the upstream when nothing is approved. A round that only sent comments approved nothing, so its commits are in the next round too. If the newest round has no entry with `status` `open` and every commit of the round is in `approved`, the person approved the work. A round with no commits (every commit is already approved) has nothing to approve, so with no open entry it counts as approval too: the person can end it only with "Approve" or "Approve and push". Restore the title and continue with "Push after approval". Otherwise answer the round from step 1, then start the wait again, mark it again and end your turn with one line saying the round is answered.

## Push after approval

Both kinds of approval start the same way:

1. If `~/.claude/skills/self-review/scripts/collect-gate.py` exists, run `python3 ~/.claude/skills/self-review/scripts/collect-gate.py --gate push`, which keeps the person's resolved comments.
2. Check that `git rev-parse HEAD` equals the newest `reviews[].head`. If it does not, you committed after the approval, and those commits are unreviewed. Stop before rebasing and report it.
3. Find the base, the merge-base of HEAD with the upstream, else with the default branch. Check that `git rev-list --count --min-parents=2 <base>..HEAD` prints `0`. If it does not, the branch has a merge commit. The rebase in the next step would flatten it, and would copy any merged commits that are not on the upstream yet, such as another unpushed branch. Stop before rebasing and report it.
4. Squash the fixup commits onto the base: `GIT_SEQUENCE_EDITOR=: git rebase -i --autosquash <base>`. If the rebase conflicts, run `git rebase --abort`, stop and report it.
5. Check that the rebased tree is the tree the person approved: `git diff --quiet <newest reviews[].head> HEAD` exits 0. If it does not, the rebase changed the result. Stop and report it.
6. Run the repo's tests on the result.

After "Approve" (the newest round has no `push`), tell the person the commits are squashed and tested, and push only when they say so.

After "Approve and push" (the newest round has `"push": true`), push without asking if every check below passes. If one fails, do not push: stop and tell the person which check failed and why. The exception is check 2 refusing the branch itself, which is described under it.

1. No entry has `status` `open`.
2. From the repo root, `uv run <this skill's directory>/deploy-branch.py <branch>` exits 0, where `<branch>` is the output of `git branch --show-current`. If that prints nothing, HEAD is detached and this check fails. If the script exits 1, it prints the reason. The script refuses in these cases:
   - The branch is the default branch, or GitHub lists it as protected.
   - A workflow's `on.push.branches` lists the branch, or lists a glob or a `!` pattern, which matches every branch.
   - The branch is `production`, `preprod`, `staging`, `develop`, `master` or `main`, or its name ends in `-built`, in any letter case.
   - The person named the branch in `info/deploy-branches` in the repo's git common directory (`git rev-parse --git-common-dir`). The file lists one branch per line and is never committed.
   - It cannot check: the GitHub API fails, `origin` is not on GitHub, or a workflow file does not parse.

   A personal repo skips all of these except an empty branch name: the script exits 0 for any other branch when the GitHub owner of `origin` is listed in `${XDG_CONFIG_HOME:-$HOME/.config}/diffsplainer/personal-owners`. The file has one owner per line, compared without regard to letter case, and ignores blank lines and lines that start with `#`. A missing or empty file lists no owner, so every repo is a work repo. If the owner cannot be read (`origin` is not on GitHub or has more than one push URL), the script refuses as "cannot check".

   When the script refuses because the branch is a deploy, default, protected or workflow-triggered branch, or is in `info/deploy-branches`, a work repo never takes that push, so do not ask to push that branch. Name a feature branch from `summary`: a ticket key that matches `[A-Za-z0-9-]+` (for a URL, the key it ends in; omit it when there is none) plus a slug of `title`, such as `BH-740-restyle-buttons`, or the slug alone. Run `deploy-branch.py <feature-branch>` on it: if that exits 1, stop and tell the person the reason. On exit 0, say in one clause why the current branch cannot be pushed, and ask "Push N commit(s) (shas) to origin/<feature-branch>?". On a yes, push with `git push origin HEAD:refs/heads/<feature-branch>`, which creates or moves no local branch, and with no `-u`. When the script refuses because it cannot check, do not push: stop and report the failed check.
3. The rebase ran without conflicts.
4. The HEAD, merge-commit and tree checks above passed.
5. The tests pass on the rebased result.

Push only this branch, to a remote branch of the same name: `git push origin HEAD:refs/heads/<branch>`, with `-u` when the branch has no upstream. A bare `git push` can push other branches or a differently named upstream, depending on `push.default`. Never use `--force`: the rebase changed only unpushed commits, so a rejected push means the remote changed. Stop and report it. A rebase onto the base branch that only resolves conflicts in commits the person already approved and pushed is a different flow: the person approves only the conflict resolution, and the push uses `--force-with-lease`. Follow "Rebase of approved commits" in the `review-before-push` skill, and if that skill is not installed, stop and report it. When the push succeeds, list the pushed commits.

## Rules

- Write only `reply` on the entries and the top-level `summary` and `verdicts`. Never change `status`, `body`, `quote`, `diff`, `sha`, `lines`, `id`, `created`, `reviews` or `approved`. The person resolves entries and approves commits ("Approve" or "Approve and push") in Diffsplainer.
- Keep every field you do not know, on every entry and at the top level.
- Do not add, delete or reorder entries.
- If the file is not valid JSON, do not write to it. Tell the person.
- Never push, rebase or squash before the person approves. Then follow "Push after approval". The exception is a rebase onto the base branch that only resolves conflicts in commits the person already approved and pushed: follow "Rebase of approved commits" in the `review-before-push` skill.
