# Changelog fragments

Every pull request with a change users would notice adds one file here
instead of editing `CHANGELOG.md`, so parallel pull requests never conflict.
At a release, `towncrier build --version <version>` moves all fragments into
`CHANGELOG.md` and deletes them (see `CONTRIBUTING.md`).

- File name: `+<short-slug>.<type>.md`, for example
  `+tracklist-order.fixed.md`. The leading `+` means the entry is not tied to
  an issue number.
- Types, in the order they appear: `added`, `changed`, `deprecated`,
  `removed`, `fixed`, `security`.
- Content: the text of one bullet in plain English Markdown, without the
  leading `- `. Wrap lines at about 80 characters; no indentation needed.
- Preview: `towncrier build --draft --version next`.
