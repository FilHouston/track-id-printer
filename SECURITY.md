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

## Threat model

- The web interface is served on the device's Wi-Fi interface only, never on
  the Ethernet side (the DJ network).
- Everyone who knows the password of the access point (it is printed on a
  receipt when the access point is opened on demand) or who is on the Wi-Fi
  client network the device joined is trusted to reach the login page. The
  admin password, a login throttle (per client and across all clients) and
  server-side sessions protect everything behind it. A person who may reach the
  login page can still try passwords at a limited rate and, while an attack is
  running, lock the login for a while.
- The interface uses HTTP without TLS ([ADR 0016](docs/adr/0016-web-interface-stack.md)).
  On a shared Wi-Fi network, or for someone who knows the access point
  password, the session cookie and the admin password can be observed. Prefer
  the device's own access point to a shared network, change the access point
  password in the web interface (Network, Access point) when it may have become
  known, and keep the access point closed when it is not needed. Logging out,
  changing the admin password and a factory reset end sessions on the device.
- Physical access to the device and the DJ network are out of scope, except for
  the documented validation of the input the device parses from there
  (network packets, `export.pdb`).
- An unauthenticated client can make the web server buffer an upload (up to
  the size of an update bundle) before the login is checked. The number of
  simultaneous connections is limited to bound this, but a client on the Wi-Fi
  can still keep the web interface busy.

## Supported versions

Only the latest published release and the latest commit on `main` are
supported.
