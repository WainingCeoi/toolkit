# Getting started

On a Mac with Apple silicon, install these prerequisites before the first run.

- macOS Command Line Tools (`xcode-select --install`) for Git, Make, and `python3`.
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs and manages Python for Toolkit.
- Node.js on `PATH` (for example, `brew install node`). The supported range is `^22.22.2 || ^24.15.0 || >=26.0.0` in [frontend/package.json](../frontend/package.json).
- [pnpm](https://pnpm.io/installation) 12.23+ within 12.x, available on `PATH` (for example, `brew install pnpm`).

uv manages Toolkit's Python runtime using the pin in
[backend/.python-version](../backend/.python-version).

Run this command from the `toolkit` project folder in Terminal.

```bash
make dev
```

The first start installs dependencies from the lockfiles and creates
`backend/.env` from the example if needed. Later starts reuse installed
dependencies when they match the lockfiles. The FastAPI backend and Vite
frontend reload on source changes.
After pulling the pnpm migration, `make dev` rebuilds the old frontend dependency
directory on its first run.

Open the frontend address printed in Terminal, normally
[http://127.0.0.1:5173](http://127.0.0.1:5173). The backend normally listens on
port 8000. Keep Terminal open while using the app and press **Ctrl-C** to stop
both services.

After preparing the checkout, run `make test` to run both test suites in
parallel, followed by the remaining checks and the frontend build.

Start from **工作台 / Workspace** or open **工具库 / Tool Library** for all
enabled tools. Press **/** to search by Chinese or English name in either
interface language. New tools appear at the end of **已打开 / Open tools**.
Switching tools keeps their positions and form entries intact. Reloading
the tab restores the list in most recently used order.

Use **语言 / Language** and **外观 / Appearance** at the bottom of the sidebar.
The menus open above the selected row. Press **Esc** or click outside to close.

- **自动 / Auto** follows the browser's preferred language. Chinese locales
  use Simplified Chinese and all other locales use English. Choose **简体中文**
  or **English** for a fixed language.
- **跟随系统 / System** follows the operating system's color scheme. Choose
  **浅色 / Light** or **深色 / Dark** for a fixed appearance.

Both settings take effect immediately and are saved in this browser when
local storage is available. Switching languages leaves running tasks and
form entries intact. File names, user content and raw diagnostic logs keep
their original text.

Use **任务中心 / Task Center** to see the current or latest task for each tool.
Filter by **进行中 / Running**, **等你操作 / Needs input** or **已结束 / Finished**.
Open a row to continue or check a failure. Keep the tab and service open.
After a reload the tab can reconnect to server jobs while their records
remain available. Local forms and confirmation steps can reset.

See the [tool guide](tools.md) for additional apps and the
[development guide](development.md) for command options.
