# Security

## Reporting a problem

Please **don't** open a public issue for a security problem. Use GitHub's private reporting instead: on the project page, go to the **Security** tab and click **Report a vulnerability**.

Never paste API credentials, `.env` contents, database files or logs containing customer names into an issue or report. If you need to show an example, replace real names and IDs with made-up ones.

## How the project protects you

- **Read-only API access.** The dashboard only reads from Sophos. Create its credential with the read-only role, so a leaked secret can't change anything.
- **The secret stays on your server.** It lives in `.env`, which Git ignores. The web container is started without it; only the collector container has it.
- **Passwords are hashed.** Sign-ins are stored as bcrypt hashes in `data/users.json`, which only the dashboard's own user can read.
- **Password guessing is limited.** After 5 wrong passwords a user name is locked for 15 minutes, and each computer is limited to 10 wrong passwords a minute, across all browser sessions. Every sign-in, failure and lock is logged.
- **Idle sessions end.** People are signed out after 2 hours without activity.
- **Safe exports.** CSV downloads are protected against spreadsheet formula injection.
- **Hardened containers.** The Python containers run as an ordinary user with all Linux capabilities removed, and no container can gain new privileges.
- **Encrypted traffic.** The proxy serves HTTPS only (TLS 1.2 and 1.3), redirects plain HTTP, sends browser security headers, hides its version and rate-limits each visitor. Replace the self-signed certificate with one from your own CA when you can.
- **Not exposed directly.** The dashboard itself isn't published on any port; only the proxy is.
- **Tenant API (optional, off by default).**
  - Reachable only from containers attached to a private, internal Docker network. It has no port on the server, and the network has no internet access.
  - HTTPS with a certificate from a small certificate authority unique to each installation. Clients trust that certificate rather than switching checking off.
  - The API container gets none of the settings file's secrets. It can read only the tenant file the collector writes (ID, names, billing type, region, API host, active, readable, dates, and product codes without counts or prices) and its own key store. It can't see billing data, prices or credentials, and has no endpoint that changes anything.
  - One key per tool, shown once, stored only as a SHA-256 hash, compared in constant time, expiring after 365 days, and revocable at once.
  - Per-key rate limits, and callers with repeated failed keys are blocked for a minute.
  - Every request is logged with the tool's name, never its key. The container runs with a read-only file system.
  - Its files live in two top-level folders, `api-data` and `api-certs`, created by the scripts. They're never inside a folder another container can write to, so no container can redirect them. The certificate authority's private key is visible only to the API container, and the authority can only vouch for the API's own name.
  - New keys never appear in Docker's logs. Key changes are recorded in `api-data/audit.log` with who made them.
  - The server certificate renews itself before it expires.
  - Known trade-offs: until role-based access is added, every signed-in dashboard user can see the API clients page and revoke keys. Containers attached to the private network can reach each other, so attach only trusted tools. Every key can read the whole tenant list (no per-tool limits yet).
- **Purging inactive tenants is deliberate and reversible.**
  - It's command line only, never removes an active tenant, and refuses to run after a failed collection.
  - It asks you to type `yes`, and saves a private backup of the database first.
  - A tenant must have been missing from Sophos for at least 30 days, even when named directly, so one odd listing can't lead to a deletion.
  - Each purge is recorded in `data/purge.log` with who ran it.

## Recommendations

- Keep the server inside your network or behind a VPN. Don't expose it to the internet.
- Rotate the Sophos API secret on a schedule, and immediately if you think it was exposed.
- Update regularly with `bash update.sh`. It also fetches security patches for the base images.
- On GitHub, merge the pull requests Dependabot opens for dependency updates, then run `bash update.sh`.
- Include the `data` folder in your server backups; it holds history that can't be re-downloaded.
- Tenant API: give each tool its own key, revoke keys for tools you retire, and rotate any key you think was exposed (revoke first, then add a new one).
