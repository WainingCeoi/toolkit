# Toolkit tools

| Desktop label | Tool | What it does |
| --- | --- | --- |
| 视频重封装 | Remux Processor | Repackage selected video, audio and subtitle tracks without re-encoding. |
| 磁链采集 | Magnet Scraper | Collect magnet links from video pages and remove duplicates. |
| 种子下载 | Torrent Downloader | Review a torrent's files, select what to keep, and send it to BitComet. |
| 网页图片转 PDF | Web Images to PDF | Capture images from a web page into one PDF. |
| Word 转 PDF | Doc to PDF | Convert Word documents to PDFs, accepting tracked changes and removing comments. |
| 文档转 Markdown | Doc to Markdown | Convert PDFs, Office documents, and images into Markdown text. |
| WhatsApp 导出 | WhatsApp Chat Exporter | Export one WhatsApp chat as a ZIP with JSONL, replies, reactions, and local attachments. |
| 文件归集 | File Gatherer | Move files of selected types from nested folders into one folder. |
| 缓存清理 | Cache Purge | Find cache and junk files, review the results, then delete them. |
| 照片图库精简 | Photos Library Filter | Create a copy of a Photos library without its caches, preserving originals and edits. |
| 依赖升级 | Dependency Upgrader | Review and apply package, runtime and GitHub Actions updates, with an optional commit. |
| 优选 IP 订阅 | Optimized-IP Subscription | Replace server addresses in proxy configurations and generate subscription links. |

## Following a task

Open a task from the [desktop workspace](getting-started.md) to see its current
stage, elapsed time, and any action it needs. A processed count includes failed
items. Check the final success and failure counts before using the output.

- **视频重封装** runs up to four files at once by default. Choose one to eight
  under **同时处理**. Each segment follows a file in list order. Filter by state
  and expand a row for paths, elapsed time, or FFmpeg errors. Stopping keeps
  successful outputs and interrupts active files. The output directory must be
  separate from the inputs. Existing outputs with matching names are overwritten.
- **Word 转 PDF** shows document cleanup, a single LibreOffice batch, then ZIP
  packaging. **文档转 Markdown** shows the current document. Review any failed
  items before downloading the successful files.
- **网页图片转 PDF** waits for you to scroll to the bottom in Chrome. Once all
  images have loaded, choose **我已滚到底，开始采集**. For **种子下载**,
  **已提交** means BitComet accepted the request. Follow the download in BitComet.
- **文件归集** moves files immediately after scanning. **缓存清理** permanently
  deletes the entire confirmed list. Rescan after changing folders or rules,
  or when the 30-minute preview expires.
- **照片图库精简** verifies the plan in a dry run first. Check the destination
  carefully before confirming. Writing scans the source again and can remove
  extra files in the destination. The dry run does not list those deletions.
  If Toolkit loses the task record during a write, some files may already
  have been copied or deleted. Check the destination and repeat the dry run
  before syncing again.

## Additional apps

Install these only if you use the corresponding tool:

| Tool | Required app or package |
| --- | --- |
| Remux Processor | [FFmpeg](https://ffmpeg.org/) — with Homebrew: `brew install ffmpeg` |
| Torrent Downloader | [BitComet](https://www.bitcomet.com/) — enable both switches under **Options → Remote Access** and set a username and password. |
| Web Images to PDF | [Google Chrome](https://www.google.com/chrome/) |
| Doc to PDF | [LibreOffice](https://www.libreoffice.org/) — with Homebrew: `brew install --cask libreoffice` |

Setup includes [MinerU](https://github.com/opendatalab/MinerU) for Doc to Markdown.
The first conversion can take longer while MinerU downloads its models.
The converter uses MinerU 4's local parsing tiers: Standard by default for PDFs
and images, or native Flash parsing for Office files. Basic uses smaller OCR,
table, and formula models; Advanced spends more time on difficult layouts.

## Magnet Scraper

Configure automatic magnet scraping in **磁链采集 → 采集设置**. Set the
source website and last watched video URL, then save. Changes apply immediately.
The scraper reads and saves only `WEBSITE_URL` and `CUTOFF_VIDEO` in
`backend/.env`. See the [example](../backend/.env.example) for both URLs.
Successful automatic runs advance the stopping point.

## Optimized-IP Subscription

Copy a subscription link into a client on this Mac. Links use `127.0.0.1`
and the current API port. Keep Toolkit running for refreshes. If you change
the port, load the saved subscription from history to copy the new link.
You can also export Raw, Clash or Surge files. Keep them private because
they include the node credentials.

## Torrent Downloader

Use the local BitComet installation or select a saved BitComet device such
as a NAS. Toolkit sends the task to the selected device from this Mac.

## Dependency Upgrader

**扫描依赖** finds `pyproject.toml`, `package.json`, `.python-version`,
`.bun-version` and [GitHub Actions workflows](#github-actions-workflows).
In Git repositories, scanning and applying only target tracked files. This skips
folders ignored by `.gitignore` and other untracked projects. Files already
tracked by Git stay eligible even if a later ignore rule matches them.
Outside Git repositories, the tool scans the folder recursively. Uncheck
**应用后自动提交 Git 变更** to apply updates to those projects.

When several projects have updates, each scan starts with none selected.
Check the projects to upgrade or use **全选可升级项目** to select all of them.
The **应用** button counts updates in the selected projects and stays disabled
until you select one. If only one project has updates, it opens for review
without a checkbox. Projects with scan errors open automatically.
Click a project name to inspect its files without changing the selection.

**应用** applies all reviewed updates in the selected projects. Git checks
and optional commits cover those projects only. An update can also change
a shared workspace lockfile. For Bun, pnpm, runtime pins and workflows, Toolkit writes
the reviewed versions. If a reviewed entry has changed, Toolkit reports
that file as stale and asks you to scan again.
If the result belongs to another folder, the page prompts you to scan the
selected folder before applying.

Toolkit first finds eligible files, then groups checks
that need to run together. Independent groups run in parallel. Python's
default thread pool sizes the scan according to the CPUs available to the
backend. As each worker finishes, it takes the next waiting group.

A project's frontend, backend, runtime pins and workflows can be checked at the same time.
Members of a uv workspace share one dependency resolution. Projects sharing
a pnpm workspace or lockfile are checked in sequence. A pnpm lockfile refresh
also waits its turn if it could change files while Toolkit copies a uv workspace.

A `backend/` and `frontend/` pair still counts as one project for selection.
**应用** updates up to four independent projects at a time and processes
each project's dependencies before its runtime pins. Projects that share
a workspace or lockfile update in sequence. Optional Git commits run in
order after the updates finish.

After applying, the result shows actual version changes by project and file.
Open the notices to see any updates that failed, and the
commit list to see the commit hashes and files.

Scanning previews uv dependency upgrades for individual projects and for
workspaces with all members inside the workspace root. The project’s `uv.lock`
is written only when you select **应用** and there are uv dependency upgrades
to apply.
Temporary uv staging skips unreadable directories unrelated to resolution.
Scanning refreshes pnpm lockfiles before you choose projects. To apply from
the [CLI](cli.md) or API, pass the reviewed scan's job ID as `scan_job_id`
for the same folder. To limit the operation, pass `project_roots` as a
nonempty list of exact `project.root` values from scan targets with updates.
Omitting `project_roots` applies the entire scan.

For JavaScript projects, install the project's package manager on `PATH`.
Toolkit checks `packageManager` in `package.json`, then lockfiles and project
settings. A `bun.lock`, `.bun-version` or `bunfig.toml` identifies a Bun project.
Workspace members share their root lockfile. Convert a binary `bun.lockb`
to `bun.lock` before upgrading. Projects with no markers keep the pnpm default.

Toolkit asks `bun update --latest` for versions in a temporary directory.
It skips dependencies named after the Bun workspace root or any of its members,
even when the declared version range excludes the local version. This keeps
upgrades from switching between local and registry packages. If a dependency
becomes local after the scan, Toolkit marks the affected file as stale.
Applying the reviewed changes updates `package.json` and runs
`bun install --lockfile-only --ignore-scripts`. It leaves `node_modules` alone.
Run `bun ci` in the updated project to install the locked packages.

Only entries in `dependencies`, `devDependencies`, and
`optionalDependencies` written as `1.2.3`, `^1.2.3`, `~1.2.3`, or `>=1.2.3`
are upgraded. Anything else is left unchanged and is not listed, including
`peerDependencies`, partial versions such as `^1.2` or `1.x`, pnpm `catalog:`
entries (and the catalog versions in `pnpm-workspace.yaml`), `workspace:`
links, aliases, dist-tags, URLs, and compound ranges.
For stable version declarations, both tools use only stable releases.

Dependency Upgrader checks exact Python pins in `.python-version` against
uv's available Python versions. It proposes the newest available stable patch
within each pin's current major and minor version. For an exact `.bun-version`
such as `1.4.5`, it checks the latest stable Bun release. Use your project's
version manager to install the chosen versions after applying the change.

### GitHub Actions workflows

Each `.yml` or `.yaml` file directly under `.github/workflows/` is a separate
manifest in the project. It can have updates even when all packages are current.
Review the location of each update in the workflow and check major changes
for compatibility before applying. Toolkit checks versions independently.
For example, a new uv release still needs to support the Python version and
platforms you use in CI.

For a step such as `uses: astral-sh/setup-uv@v10`, the action's tag and the
installed uv version are separate entries. Toolkit checks numeric release
tags and full commit SHAs of public GitHub actions. It keeps a major or minor
tag when that tag points to the new release, otherwise it uses the published
release tag. An action pinned to a full SHA stays pinned. The preview shows
both versions and commit hashes. Applying also updates a matching version
comment such as `# v10.3.3`.

| Setup action | Version input in `with` | Release source |
| --- | --- | --- |
| `astral-sh/setup-uv` | `version` | uv on GitHub |
| `oven-sh/setup-bun` | `bun-version` | Bun on npm |
| `pnpm/action-setup` | `version` | pnpm on npm |
| `actions/setup-node` | `node-version` | Node.js distribution index, including Current |

Numeric tool versions retain their precision, such as `22` or `22.1.0`.
References to a scanned `.bun-version` or `.python-version` stay intact.
Only the source file is updated. A Python series such as `3.14` in a referenced
`.python-version` is valid and stays on that series without a patch pin.
Toolkit leaves shell commands, local actions
and Docker images alone. It flags dynamic expressions, matrix values,
unsupported version files and workflows with YAML aliases for manual review.

Concurrent checks share public release lookups for one scan. GitHub checks
use the latest published release and up to 100 tags per repository. They
start anonymously. If GitHub reports that the anonymous quota is exhausted,
Toolkit uses the backend's existing GitHub CLI login for read-only release
and tag lookups on `github.com` until the quota resets. This includes uv.
Toolkit never prompts for credentials. If the fallback fails, check
`gh auth status` on the backend or retry after the displayed reset time.
An unavailable release, an unverified SHA or an unresolved rate limit
appears as a skipped check. Other updates remain available. Applying uses
the reviewed versions without contacting release servers again. If the
workflow has changed since the preview, rescan before updating it.

## WhatsApp Chat Exporter

Open **工具库 → WhatsApp 导出**. Search or filter
the chats synced by the native WhatsApp app on the Mac running Toolkit. Select
one direct or group chat, then click **导出 ZIP** to download
`WhatsApp_<chat name>.zip`. The ZIP contains a single folder with the same name,
with `messages.jsonl` and `media/` directly inside it. The first line of
`messages.jsonl` contains `chat_id` and `chat_name`. Every following line contains
one message with `sender_id` and `sender_name`. Your own messages use `Me` as
`sender_name`. For incoming messages, the exporter uses the local name of the
direct chat or group member when available, then tries the sender's WhatsApp
profile name by matching `sender_id`. If no name is found, including for group
system messages without a sender, `sender_name` is `null`.
Reactions are recorded on the message they apply to.
Locally available attachments, stickers, and thumbnails are saved under `media/`.
`attachment_name` keeps the original document filename when available, and
`attachment_path` points to the file relative to the conversation folder.
Files that are absent locally are marked `missing_local`. The ZIP and folder use
the chat name shown in the app, with underscores for characters such as `/`.
WhatsApp can stay open during the export.
