# Releasing: versions and the changelog

Every change players will notice gets a version number and a line in
[`dontblunder/CHANGELOG.md`](../dontblunder/CHANGELOG.md), which the site shows
at `/changelog`. The footer of every page shows the current version.

## Versioning

Semantic versioning, MAJOR.MINOR.PATCH:

| Bump | When | Example |
|---|---|---|
| PATCH | fixes only | 0.12.0 → 0.12.1 |
| MINOR | new features, or changes players will notice | 0.12.1 → 0.13.0 |
| MAJOR | big changes to how things work for players (e.g. a rating reset) | 0.x → 1.0.0 |

While the site is in beta it stays at 0.x; 1.0.0 is the public launch.
Behind-the-scenes changes (tests, docs, tooling) don't need a release.

## Making a release

In the same pull request as the change:

1. Add a section at the top of `dontblunder/CHANGELOG.md`:

   ```markdown
   ## 0.13.0 · 2026-11-02 · Short title
   ### New
   - What players can now do, in plain words. Links like [Clubs](/clubs) work.
   ### Changed
   - …
   ### Fixed
   - …
   ```

   Use only the headings that apply. Write for players, not developers.
2. Set the same version in `pyproject.toml`.

`tests/test_changelog.py` fails if the two versions differ, if versions or dates
go backwards, or if a section is empty. After merging, you can tag the release:
`git tag v0.13.0 && git push origin v0.13.0`.
