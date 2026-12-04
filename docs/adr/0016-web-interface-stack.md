# 0016: Web interface stack

- Status: accepted
- Date: 2026-12-04

## Context

The web interface ([ADR 0014](0014-wifi-client-and-timed-access-point.md),
[docs/settings.md](../settings.md)) is the only way to configure the device. It
runs on a Raspberry Pi Zero 2 W next to the data path, is reachable over Wi-Fi
only and is security-relevant: it protects the settings, can restart the
device and accepts uploads. It needs sessions, protection against cross-site
request forgery, form validation with field-level errors, file download and
upload, and a layout that works on a phone.

Constraints:

- Every dependency must be compatible with GPL-3.0-or-later and listed in
  [docs/licenses.md](../licenses.md).
- The image is small and has no internet access in the field: no CDN, no web
  fonts, no build step for the front end.
- The web interface must never get in the way of the data path
  (invariant 1), so it must not block the process or use much memory.

## Decision

**Framework: Flask** (BSD-3-Clause) with server-rendered Jinja2 templates. It
brings Werkzeug, Jinja2, MarkupSafe, itsdangerous, click and blinker (all
BSD-3-Clause or MIT). Flask gives signed cookie sessions, request parsing with
upload limits, template auto-escaping and a test client; the project writes
the rest (CSRF token, login throttling, headers) in a few small modules.

**Front end: HTML forms, plain CSS, almost no JavaScript.** Every page works
as a classic form post with a redirect. A small vanilla JavaScript file
(served from the device itself) fills the browser's time and time zone into
form fields, asks for confirmation before a restart, redraws the receipt
preview while a form is edited and refreshes the status page. The CSS is
mobile-first and hand-written. A content security policy of
`default-src 'self'` forbids inline scripts and styles and any external
resource.

**Server: waitress** (ZPL-2.1), a pure-Python WSGI server with a thread pool,
request size limits and no dependencies. The Free Software Foundation lists
the Zope Public License, versions 2.0 and 2.1, as a "lax, permissive
non-copyleft free software license which is compatible with the GNU GPL"
(<https://www.gnu.org/licenses/license-list.html#Zope2.0>, checked on
2026-12-04). Werkzeug's development server is not meant for production and
is not used for the device.

**Binding.** The app factory takes the address to bind to and refuses the
wildcard addresses (`0.0.0.0`, `::`) and link-local addresses (the fallback
range of the Ethernet side) unless the caller forces it explicitly. The device
service passes the address of the Wi-Fi interface; the development command
`track-id-printer web` binds to `127.0.0.1`.

**Device service interface.** The app talks to the device through a small
protocol (`SetupHooks`: test print, restart, factory reset, clock, status,
activity notification), so it can be developed and tested without hardware and
without importing the service.

## Consequences

- Two runtime dependencies are added (Flask with its six dependencies, and
  waitress); all are permissively licensed. This is more code than the
  standard library's `http.server`, but sessions, escaping and request parsing
  are well-tested instead of home-grown, which matters for a service that
  guards settings.
- Pages need no build step and work without JavaScript, apart from filling the
  clock and the time zone.
- The interface is served over plain HTTP: the access point is WPA2-protected
  and a self-signed certificate would only train users to click through
  warnings. Cookies are therefore not marked `Secure`; they are `HttpOnly` and
  `SameSite=Strict`.
- Sessions are signed with a key generated at every start, so a restart logs
  everybody out.

## Alternatives considered

- **Standard library only (`http.server`):** no new dependencies, but sessions,
  multipart parsing, escaping and CSRF would all be written and audited by
  this project. Rejected for a security-relevant interface.
- **Bottle (MIT):** a single file, but less structure for templates and tests
  and a smaller ecosystem; Flask's extra dependencies are small and pure
  Python.
- **Werkzeug's development server:** not intended for production use.
- **A single-page application or a front-end framework:** needs a build step,
  more code on the device and more attack surface for no benefit on a handful
  of forms.
