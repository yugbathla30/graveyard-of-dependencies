# Security policy

## Reporting a vulnerability

Please report security problems privately by email to **yug.bathla30@gmail.com**. Do not open a public issue for a vulnerability.

Include, where you can:

- what the problem is and which component it affects (for example the API, the URL parser, the HTTP client or the Docker image);
- steps or a request that reproduce it;
- the version or commit you tested.

You can expect an acknowledgement of your report. This is a small project maintained by one person, so there is no fixed response-time guarantee. Fixes are made in the main branch.

## Supported versions

Only the latest commit on the main branch is supported.

## Security model

The full description is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#7-security). In short:

- **Outbound requests.** The service contacts five fixed hosts only (`registry.npmjs.org`, `pypi.org`, `api.github.com`, `raw.githubusercontent.com`, `api.osv.dev`), over HTTPS on port 443 with no userinfo. Redirects are followed only
  for `GET`, only to the same host, and at most 3 times. Users cannot choose a host.
- **Repository URLs.** Only `github.com` and `www.github.com` references are accepted, with strict owner and repository patterns. Other schemes, userinfo, ports, IP literals, whitespace, control characters and encoded characters are rejected before any network call.
- **No code execution.** Uploaded and fetched manifests and lock files are parsed as text. Nothing is installed, imported or run.
- **Bounded input.** Uploads are limited in file count and size, manifests over 2 MB are rejected, upstream responses have size caps, and scan and graph sizes are capped.
- **Optional API token.** When `GRAVEYARD_API_TOKEN` is set, every `/api/v1` route except `GET /api/v1/health` needs `Authorization: Bearer <token>`, compared in constant time. The interactive API docs are disabled while it is set.
  There are no user accounts or per-user permissions.
- **Secrets.** `GITHUB_TOKEN` is sent to `api.github.com` only, never to `raw.githubusercontent.com`. Settings print with tokens masked, and the health endpoint reports only whether a GitHub token is configured. Keep `.env` out of version control (it is in `.gitignore`).
  A GitHub token needs no scopes; do not grant write access.
- **Stored data.** Uploaded manifest contents are kept in the database so projects can be re-scanned. Anyone who can read the database can read them.
- **Rate limiting.** Per client IP on the three routes that start outbound work. It is in memory and resets on restart.
- **Responses.** `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY` are set. Errors never include stack traces or tokens.
- **Container.** The Docker image runs as a non-root user.

Not provided: TLS termination, CORS configuration (same-origin is assumed) and user accounts. If the service is reachable from outside a trusted network, run it behind a reverse proxy with TLS and set `GRAVEYARD_API_TOKEN`.
