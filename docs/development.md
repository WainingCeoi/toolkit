# Development

## Commands

Run these commands from the project root after installing the
[prerequisites](getting-started.md).

| Command | When to use it |
| --- | --- |
| `make` or `make help` | Show the commands and options. |
| `make dev` | Prepare dependencies and start both services with automatic reload. |
| `make init` | Preview and confirm a destructive local reset, rebuild the environment, and exit. |
| `make test` | Run both test suites in parallel, then run code checks and the frontend build. |

Use `make dev PORT=9000 FRONTEND_PORT=5174` to change either port. Both services
bind to loopback. If a requested port is occupied, choose another port or stop
the process using it. Bun's API proxy and the backend's development CORS origins
follow these settings.

After editing `backend/pyproject.toml`, run `make dev` to refresh the environment.
Commit any resulting changes to `backend/uv.lock` with the project metadata.

With the API running, preview a frontend build locally by running
`bun run build` and then `bun run preview` from `frontend/`.
After type checking, the build clears `frontend/dist/` and emits separate
JavaScript files for the tools. Deploy the whole directory so each tool can
load when you open it.
Set `API_PORT` on the preview command if the API uses a port other than 8000.
Use `bun run preview --port 5174` to preview alongside `make dev`.

`make dev`, `make init`, and the frontend checks in `make test` accept the Bun
range in [frontend/package.json](../frontend/package.json) (`engines.bun`).
CI installs the exact release in [frontend/.bun-version](../frontend/.bun-version).
You can upgrade Bun locally within the supported range without editing that file.

Use `bun add` and `bun remove` in `frontend/`. Commit `package.json` and
`bun.lock` together. The development launcher and CI use `bun ci`, and
`make test` checks the prepared packages offline in a temporary workspace.
For a quick run, `bun run test` in `frontend/` runs each test file in an
isolated environment with Happy DOM. The test setup blocks network requests.

## Local reset

Run `make init` only when you want to reset this checkout. The preview uses
Git's ignore rules, including local and global exclusions. It can include
`backend/.env`, SQLite data and saved device settings, dependencies, build output,
caches, ignored local notes, and editor settings. Make a choice for any nested
repository in the preview, then type `reset` to approve the listed deletions.
The command rebuilds the dependencies, backend configuration, and local SQLite
stores.

## Checks

Run `make dev` and stop it with **Ctrl-C** to prepare a fresh checkout for testing.
For setup without launching services, run `(cd backend && uv sync --locked --dev)`
and `(cd frontend && bun ci)` from the project root.
`make test` prints its temporary run directory, which contains `backend.log` and
`frontend.log` for the selected suites, including the frontend build results.
The terminal shows live pytest case counts and Bun file and case counts.
Piped output and CI show a single test summary. The remaining checks appear
under backend and frontend headings. Failures include the tail of the relevant
step's log. Press **Ctrl-C**
to stop both suites.

Use `TEST_SUITE=backend` or `TEST_SUITE=frontend` for one suite and its checks.
`TEST_WORKERS=auto` lets Bun choose the number of frontend workers. A
positive integer sets the worker limit, and `TEST_WORKERS=0` runs serially.
Pytest always runs serially.

[GitHub Actions](../.github/workflows/ci.yml) runs `make test` on Ubuntu 24.04
for pull requests, pushes to `main`, and manual runs from the Actions tab.
Run the same full suite locally on your Mac before committing. The automated
checks do not verify compatibility with the native Photos or WhatsApp databases.

When upgrading `backend/.python-version`, update the uv version pinned in
`.github/workflows/ci.yml` in the same change. Choose a uv release whose download
catalog includes the new Python version for Linux x86-64 and Apple silicon Macs.
