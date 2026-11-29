# Releasing

A release publishes Diffsplainer to PyPI and creates a GitHub release. Pushing a `vX.Y.Z` tag starts the release workflow, which does both.

## Choose the version

Diffsplainer is before 1.0, so:

- A release with new features or changes that break something bumps the minor version: 0.1.0 to 0.2.0.
- A release with only fixes bumps the patch version: 0.2.0 to 0.2.1.

## Bump the version

1. Create a branch from `main`, for example `release-X.Y.Z`.
2. Run `uv version --bump minor` or `uv version --bump patch`. The command changes `version` in `pyproject.toml` and the project entry in `uv.lock`.
3. Commit both files, open a PR and merge it to `main`.

## Tag the release

Tag the merge commit of the version PR, not the tip of `main`, because another PR may have merged since. Replace `<pr>` with the PR number and `X.Y.Z` with the new version:

```sh
git fetch origin
sha=$(gh pr view <pr> --json mergeCommit -q .mergeCommit.oid)
gh run list -w ci.yml --commit "$sha"
git tag -s vX.Y.Z -m "Diffsplainer X.Y.Z" "$sha"
git push origin vX.Y.Z
```

Tag only after `gh run list` shows that the CI run on that commit passed.

The release workflow fails before it publishes anything if the tagged commit is not in the history of `main`, or if the tag does not match the version in `pyproject.toml`.

## Check the release

1. Watch the workflow until it finishes. The run can take a few seconds to appear after the push, so run this again if it finds no run: `gh run watch --exit-status $(gh run list -w release.yml -b vX.Y.Z -L 1 --json databaseId -q '.[0].databaseId')`.
2. Check that PyPI lists the new version: <https://pypi.org/p/diffsplainer>.
3. Check that `uvx diffsplainer@X.Y.Z` starts and that the page footer shows the new version.

## Write the release notes

The workflow creates the GitHub release with the body "Release notes to follow." Replace it with notes written for someone who uses Diffsplainer but did not follow the work. Use the sections of [earlier releases](https://github.com/svandragt/diffsplainer/releases):

1. **Highlights**: one line per key point, at most six, verb first.
2. **Upgrade**: the command to run, and anything to do afterwards.
3. **Details**: a short section for each highlight that needs more than one line.
4. **How we checked**: the test counts and other checks.
5. **Known gaps**: what still does not work.

List the commits since the last release with `git log --oneline --no-merges <previous tag>..vX.Y.Z`. Write the notes to a file outside the repository, so that a later commit cannot pick it up, then set them:

```sh
gh release edit vX.Y.Z --notes-file /tmp/diffsplainer-notes.md
```
