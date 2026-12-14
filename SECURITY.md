# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems.

Report vulnerabilities privately through GitHub's
[private vulnerability reporting](https://github.com/FilHouston/track-id-printer/security/advisories/new)
("Security" tab → "Report a vulnerability").

Please include:

- what is affected (software version or commit, hardware revision),
- how to reproduce it,
- the impact you expect.

You will get an answer within 14 days. This is a volunteer project, so fixes
may take longer; you will be kept informed.

## Scope

Security reports are especially welcome for:

- anything that could make the device **send** traffic that disturbs a Pro DJ
  Link network (see the invariants in [docs/architecture.md](docs/architecture.md#invariants)),
- anything that could make the device **write** to players or media,
- the Wi-Fi access point, the Wi-Fi client configuration and the web
  interface (authentication, uploads, update mechanism),
- parsing of untrusted input (network packets, `export.pdb`, uploaded images).

## Supported versions

Only the latest published release and the latest commit on `main` are
supported.
