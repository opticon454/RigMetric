# Access, accounts and tokens

Who may use the web interface is chosen with environment variables. Accounts are opt in.

| `RIGMETRIC_MULTI_USER` | `RIGMETRIC_SHARED_SECRET` | Mode        | Web interface                                  | REST API and MCP                          |
| ------------------ | --------------------- | ----------- | ---------------------------------------------- | ----------------------------------------- |
| `false` (default)  | `false` (default)     | Open        | No password                                    | The API token made on the Settings page   |
| `false`            | `true`                | Shared      | One access password (`RIGMETRIC_ACCESS_PASSWORD`)  | The API token made on the Settings page   |
| `true`             | any                   | Multi-user  | Individual accounts with roles                 | Personal API tokens made under Account    |

Agents always use their own host tokens, whatever the mode. The audit log records every action in every mode.

## Paid cloud providers

[Cloud providers](cloud-providers.md) require **Shared** or **Multi-user** mode. The server refuses provider changes, cloud key changes and paid queueing with HTTP 403 in Open mode and with `RIGMETRIC_AUTH=off`. Protecting an open server with an external proxy alone does not enable cloud calls. Set `RIGMETRIC_SHARED_SECRET=true` and a valid access password, or turn on accounts.

Only administrators can manage providers and test their connections. Operators can run cloud tests after reviewing a cost estimate and confirming payment. The Settings tab explains the access requirement when unavailable.

## The default user

Every server has a **default user** (username `default`, display name "Default"). In the open and shared modes it owns everything: every plan, job and schedule is recorded against its id, and the audit log shows it as the user. When you turn accounts on later, first-time setup does not create a new account: it **claims** the default user, giving it the username, display name and password you choose and the administrator role, so every earlier run already belongs to that account. Until then the default user is locked and nobody can sign in as it. It cannot be removed.

The database records the user's **id**, never a name. The interface looks the current display name up by id, so changing a name (on **Account**, or an administrator's **Rename** on **People**) changes it everywhere at once, including for runs made before the change.

## Open and shared modes

There are no accounts, roles, **People** or **Account** pages, so the **By** column and the person filter on the audit page do not appear. The one caller is an administrator and the default user. The audit log shows whether an action came from the web interface, the REST API or MCP.

- **Open** asks for no password. Anyone who can reach the page controls the lab, including running tests on your GPU machines, so use it only on a network you trust or behind a proxy or VPN that asks for a password. The web interface shows an "Open access" notice. A page on another site cannot use it, but a script on the same network can pretend to be the web interface, so the API token in this mode keeps casual tools out rather than locking anyone out.
- **Shared** asks for one password, set with `RIGMETRIC_ACCESS_PASSWORD` (at least 12 characters) or in a file named by `RIGMETRIC_ACCESS_PASSWORD_FILE`. The server refuses to start without a usable password. A session lasts 12 hours from the last use and ends when you sign out. After 5 wrong attempts from one address, further tries are refused for 5 minutes.

### API tokens

Open **Settings**, then **API access**. Give each tool its own token and a name (for example "Claude Code"), so the audit log can say which one did what. The list shows each token's name, when it was created and when it was last used, never the token itself. A token starts with `rma_`, is shown once (with a Copy token button) and is stored only as a hash, so it cannot be read back.

- **Rename** changes a token's name without changing its secret. The audit log shows the name a token has when it is used.
- **Reset** gives a token a new secret under the same name; the old secret stops working at once.
- **Remove** deletes it; anything using it stops working.

Until a token exists, the REST API and MCP refuse every request from scripts.

```bash
curl -H "Authorization: Bearer rma_..." https://rigmetric.example.org/api/runs
```

## Multi-user mode

Everything below applies when `RIGMETRIC_MULTI_USER=true`. Everyone signs in as themselves, what they can do depends on their role, and the interface shows who started each run.

## Roles

| Role     | Can do                                                                                                                                         |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| viewer   | See everything: results, dashboards, hosts, jobs and schedules, exports and the MCP read tools                                                 |
| operator | Everything a viewer can, plus build plans, run tests now or on a schedule, cancel jobs and queue runs over MCP                                 |
| admin    | Everything an operator can, plus add and remove hosts, change host settings (maintenance, power control), manage people and read the audit log |

The server enforces roles on every request; the interface also hides controls a person cannot use.

## First-time setup

A new server has no accounts. The first person to open it in a browser is asked to choose a username and password, and becomes the administrator. This works once, and only while there are no accounts. There is no setup token: whoever deploys the server is expected to be first, so open it straight after starting it. Until someone has done that, anyone who can reach the page can.

If you cannot be first (for example the address is already shared), create the administrator on the server instead:

```bash
docker compose exec server python -m app.cli create-user alex --role admin
```

The command asks for the password; use `--password-env NAME` to read it from an environment variable in scripts.

## Signing in

Sign in with a username and password. A session lasts 12 hours from the last use and ends when you sign out, when an administrator disables or changes your account, or when you change your password from another browser. Usernames are not case sensitive.

- After 5 wrong attempts for a username from one address, further tries are refused for 5 minutes. A wrong username, a wrong password and a disabled account all give the same answer.
- Passwords must be at least 12 characters and different from the username. They are stored as scrypt hashes, never in clear.
- A person created by an administrator, or whose password an administrator reset, must choose their own password before anything else.

## Managing people (admins)

**People** lists everyone. Change a role, disable an account (it is signed out and its tokens stop working at once), reset a password (the person must change it at their next sign-in) or delete an account (their runs and history are kept, with the name as text). The last active administrator cannot be disabled, demoted or deleted.

## Personal API tokens

**Account** lets you create tokens for scripts and AI command lines. A token starts with `rmu_`, is shown once and is stored only as a hash. Give it a name (the tool that will use it) and, optionally, an expiry. The list shows each token's name, what it controls, and its dates, with **Rename**, **Reset** (a new secret under the same name) and **Revoke**.

A token controls either:

- **The whole system**: it acts with your role everywhere. Only an administrator can make one.
- **Only what I created**: it can read what your role can read, and change only the jobs, plans, schedules and runs you created. It never administers anything (hosts, settings, people), even if you are an administrator, and it cannot make or reset tokens or change a password, so it cannot lift its own limit.

Everyone else's tokens are always of the second kind. An administrator chooses when making a token. Revoke it any time. Disabling your account revokes all your tokens.

```bash
curl -H "Authorization: Bearer rmu_..." https://rigmetric.example.org/api/runs
```

## Lost administrator password

There is no emergency credential. If every administrator is locked out, reset a password from the server's command line, which needs access to the server itself:

```bash
docker compose exec server python -m app.cli set-password alex
```

The person then signs in with the new password and all their other sessions end.

## Who did what

- Plans, jobs and schedules record who created them. The **By** column on jobs shows it, and the event stream carries it.
- The **Audit** page (admins) shows where each action came from (the web interface, the REST API or MCP) and the name of the token it used. A token used for the REST API is noted on its first request and then at most once every 10 minutes; every MCP connection and tool call is noted. It lists sign-ins and failures, people and token changes, host changes, queued and cancelled jobs, plans and schedules, with the address they came from.

## Development switch

`RIGMETRIC_AUTH=off` turns authentication off entirely (everyone is an administrator, and the REST API needs no token). It is for development and tests only. Do not use it on a server other people can reach.

## Not included

Single sign-on (OIDC or SAML), multi-factor sign-in, per-project permissions and email password resets are not built. The structure (users, roles, tokens) is the place to add them.
