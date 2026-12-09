# Security

## Access

- Accounts are opt in (`RIGMETRIC_MULTI_USER`). With them everyone has their own account and role (viewer, operator or admin). Without them the server is either open (no password) or protected by one shared access password; see [access, accounts and tokens](accounts.md). **Open mode trusts anyone who can reach the page.** `RIGMETRIC_AUTH=off` is for development only.
- Browser sessions use an HttpOnly, SameSite cookie (Secure over HTTPS). Changes from a browser need an `X-RigMetric-Client` header, which a cross-site form cannot send.
- Passwords are stored as scrypt hashes. Sign-in failures are rate limited and do not reveal which usernames exist.
- Scripts and the MCP endpoint use API tokens, stored as hashes: personal and revocable in multi-user mode, one replaceable token (made on the Settings page) in the other modes. The MCP endpoint does not accept browser cookies or the web interface.
- In multi-user mode, first-time setup is open to the first visitor of a new server (there is no setup token), so open a new server straight after starting it.
- Each agent has its own host token, stored as a hash. Removing a host revokes it.
- Use HTTPS in front of the server. `?token=` exists only for tools that cannot set headers; keep access logs private.
- Every change is written to an audit log that administrators can read, in every mode.

## Secrets

API keys for the engines on a machine (set under **Hardware**, Engine API keys) are write-only. Each is stored in its own file, readable only by the server's user, in the managed secrets folder under `engine-keys/<host id>/`; it is never in the database, the audit log, an export or any API response. The server sends a host's keys to its agent over the agent connection, and the agent keeps them in memory only. A key set there takes the place of the `api_key_env` environment variable for that engine. Removing a host removes its keys.

Cloud provider keys use the same write-only managed-file implementation, under `engine-keys/cloud/`, with files at mode 0600 and private directories. They never enter PostgreSQL, audit details, exports or API responses. The server delivers them only to cloud hosts through `engine.keys`; `engine.config` carries public provider settings and prices separately. The agent keeps provider keys in memory. Provider changes and key sets/removals are audited by id without credentials.

Cloud configuration and paid queueing require multi-user or shared-password mode, including over API and MCP. Every paid request also requires live server authorisation, with independent cap and concurrency checks. Agents and cloud hosts remain trusted because they hold working keys in memory; a compromised agent cannot be made safe by an application ledger alone. Provider-side billing controls are needed for a hard vendor spend limit. See [cloud providers](cloud-providers.md).

Home Assistant tokens and similar secrets are never stored in the database, the repository, exports or the MCP output. Host settings that contain a key with `token` or `password` are refused. Secrets come from environment variables or files in `RIGMETRIC_SECRETS_DIR`.

## Running model-written code

See [quality tests](quality-tests.md#the-sandbox). The sandbox has no network and a read-only filesystem. The agent needs permission to run Docker, which is powerful on the host, so run the agent as a user you trust with that.

## Power control

Off by default per host, with a dry run, a cycle limit and a maintenance switch.

## Reporting a problem

Report a vulnerability privately through [GitHub's private vulnerability reporting](https://github.com/opticon454/RigMetric/security/advisories/new), not in a public issue. See [SECURITY.md](../SECURITY.md) for what to include and which versions are supported.
