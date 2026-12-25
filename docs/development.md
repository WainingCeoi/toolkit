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

After changing dependencies in `backend/pyproject.toml`, run
`uv lock --project backend` and commit the updated lockfile with the manifest.
Both `make dev` and `make init` check the lockfile before preparing dependencies.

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

Run `make init` only when you want to reset this checkout. Stop the app,
test runner and any process holding a local database first. The preview uses
Git's ignore rules, including local and global exclusions. It can include
`backend/.env`, SQLite data and saved device settings, dependencies, build output,
caches, ignored local notes, and editor settings. Make a choice for any nested
repository in the preview. Press Enter at the final prompt to approve the listed
deletions. Ctrl+C or any other input cancels the reset.
The command rebuilds the dependencies, backend configuration, and local SQLite
stores, then exits. Tracked files, ordinary untracked files and external
symlink targets are preserved. Cancellation or a changed preview stops the reset.

## Checks

Run `make dev` and stop it with **Ctrl-C** to prepare a fresh checkout for testing.
For setup without launching services, run `(cd backend && uv sync --locked --dev)`
and `(cd frontend && bun ci)` from the project root.
Run `make test` for both suites and their code checks. The backend runs Ruff
lint and formatting checks and uses ty to type-check both `src/` and `tests/`.
Both ty errors and warnings fail the run. To check Python types alone, run
`uv run --locked ty check --error-on-warning src tests` from `backend/`.
The frontend runs ESLint, TypeScript and the build.

Use `TEST_SUITE=backend` or `TEST_SUITE=frontend` to run one side with its checks.
Select paths relative to each package. Use pytest's `-k` or `-m` and Bun's
`-t` or `--test-name-pattern` for filters. Filters only narrow the test selection.

```bash
make test TEST_SUITE=backend TEST_WORKERS=2 BACKEND_TEST_ARGS='tests/test_cli.py -k gather'
make test FRONTEND_TEST_ARGS='src/Layout.test.tsx -t navigation'
```

The second command still runs the full backend. Both examples are partial
runs. Each Python worker uses its own temporary home, caches and SQLite files.

Pytest workers take cases from one shared queue as they finish. The default
is six workers locally and three in CI. The launcher budgets CPU and available
memory across pytest and Bun. It limits Bun to the selected files and runs the
suites in sequence when only one fits.

| Option | Effect |
| --- | --- |
| `TEST_WORKERS=auto` | Size the pools from available resources at startup. |
| `TEST_WORKERS=2` | Request up to two workers per suite. Any positive integer is valid. |
| `TEST_WORKERS=0` | Run the suites in sequence and disable internal parallelism. |

The terminal shows one row per suite. Each backend dot represents a worker
from setup through teardown. A filled dot means busy, an empty dot means idle.
The pool size stays fixed during the run. Bun shows file and test counts
separately. CI prints plain progress every ten seconds and at completion.
Redirected local output includes a final summary.

The runner prints a temporary directory containing the selected suites'
`backend.log`, `frontend.log`, JUnit XML and pytest case records. It checks
the selection against the final reports. Missing, empty or inconsistent
results fail the run. Press **Ctrl-C** to stop both suites.

[GitHub Actions](../.github/workflows/ci.yml) runs `make test` on Ubuntu 24.04
for pull requests, pushes to `main`, and manual runs from the Actions tab.
Run the same full suite locally on your Mac before committing. The automated
checks do not verify compatibility with the native Photos or WhatsApp databases.

When upgrading `backend/.python-version`, update the uv version pinned in
`.github/workflows/ci.yml` in the same change. Choose a uv release whose download
catalog includes the new Python version for Linux x86-64 and Apple silicon Macs.
