## Summary

<!-- What does this change and why? Link the issue: "Closes #123". -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation
- [ ] Hardware (`hardware/`)
- [ ] Build, CI or tooling

## Checklist

- [ ] The PR title follows [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/).
- [ ] Every commit is signed off (`git commit -s`) under the
      [Developer Certificate of Origin](https://developercertificate.org/).
- [ ] The change keeps all [invariants](../docs/architecture.md#invariants):
      no player number, no beats, no tempo master or sync, no writes to players
      or media, no DHCP server.
- [ ] Tests added or updated; they run without DJ equipment or a Raspberry Pi.
- [ ] No manufacturer data, real `export.pdb` files, secrets or personal data.
- [ ] New dependencies are GPL-3.0-or-later compatible and listed in `docs/licenses.md`.
- [ ] A changelog fragment in `changelog.d/` if users will notice the change (see `changelog.d/README.md`).
