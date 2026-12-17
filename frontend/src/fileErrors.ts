const messages = new Map([
  ['Use absolute folder paths (e.g. ~/Movies or /Volumes/T7).', '请填写绝对路径，例如 ~/Movies 或 /Volumes/T7。'],
  ['Select at least one file type.', '请至少选择一种文件类型。'],
  ['Target must be a different folder, outside the source.', '请选择来源目录之外的其他目录作为目标。'],
  ['Use an absolute folder path (e.g. ~/Library/Caches).', '请填写绝对路径，例如 ~/Library/Caches。'],
  ['Enter at least one extension / pattern.', '请至少填写一个扩展名或一条匹配规则。'],
  ['That scan has expired or was already used — scan again.', '清单已过期或已使用，请重新扫描。'],
  ['Use absolute library paths (e.g. ~/Pictures/Photos Library.photoslibrary).', '请填写图库的绝对路径，例如 ~/Pictures/Photos Library.photoslibrary。'],
  ['SRC and DEST overlap', '源图库和目标图库不能相同或互相包含。'],
  ['Another run is already writing to this destination.', '另一个任务正在写入此目标图库。'],
  ['delete skipped: the scan of SRC was incomplete', '源图库扫描不完整，已跳过目标清理。'],
  ['No folder given.', '请选择项目目录。'],
  ['An upgrade is already running for this folder.', '此目录已有依赖升级任务正在运行。'],
  ['No uv, Bun or pnpm projects or exact .python-version pins found. In Git repositories, only tracked manifests and pins are scanned.',
    '未找到 uv、Bun、pnpm 项目或指定精确版本的 .python-version。Git 仓库中只扫描已跟踪的清单和版本文件。'],
  ['Convert bun.lockb to bun.lock before upgrading.', '请先将 bun.lockb 转换为 bun.lock，再升级依赖。'],
  ['Cannot update a symlinked bun.lock.', '无法更新指向其他文件的 bun.lock 符号链接。'],
  ['A project is outside a Git repository. Uncheck “Commit after applying” or initialize a repository, commit the project files, and scan again.',
    '有项目位于 Git 仓库之外。请取消勾选「应用后自动提交 Git 变更」，或初始化仓库并提交项目文件后重新扫描。'],
  ['The preview is no longer available. Scan again.', '扫描结果已失效，请重新扫描。'],
  ['Select one or more projects with updates from this scan.', '请从本次扫描结果中选择至少一个有更新的项目。'],
  ['The uv project changed since the preview. Scan again.', 'uv 项目已变更，请重新扫描。'],
  ['The target changed since the preview. Scan again.', '目标文件已变更，请重新扫描。'],
  ['The runtime pin changed during lookup. Scan again.', '查询期间指定的 Python 版本已变更，请重新扫描。'],
  ['Target files already have staged changes. Commit or unstage those changes before applying with a commit.',
    '目标文件已有暂存的更改。请先提交或取消暂存，再应用更新并提交。'],
  ['Nothing to commit — the manifests and lockfiles are unchanged.', '清单和锁文件没有变化，无需提交。'],
  ['Unexpected JSON from pnpm outdated.', 'pnpm outdated 返回的 JSON 格式异常。'],
  ['uv is required to check for Python releases.', '检查 Python 版本需要安装 uv。'],
  ['Expected a list of Python releases from uv.', 'uv 未返回预期的 Python 版本列表。'],
])

// Match only service-generated wording. Leave paths, package names and tool logs intact.
const details: [RegExp, string][] = [
  [/^Unknown file type: /, '未知文件类型 · '],
  [/^Cannot create the target folder: /, '无法创建目标目录 · '],
  [/^Invalid pattern: /, '匹配规则无效 · '],
  [/^(.+) is not a Photos library \(no database\/Photos\.sqlite\)$/, '该目录缺少 database/Photos.sqlite，无法识别为照片图库 · $1'],
  [/^DEST must be a \*\.photoslibrary path, got /, '目标图库路径须以 .photoslibrary 结尾 · '],
  [/^DEST contains a directory symlink: /, '目标图库含有目录符号链接 · '],
  [/^unreadable directory: /, '无法读取目录 · '],
  [/^missing original for /, '缺少原片 · '],
  [/^missing edit recipe for /, '缺少编辑记录 · '],
  [/^copy failed for /, '复制失败 · '],
  [/^snapshot failed for /, '创建快照失败 · '],
  [/^verify failed: /, '校验失败 · '],
  [/^delete failed for /, '删除失败 · '],
  [/^Please give an absolute folder path, not: /, '请改用绝对路径 · '],
  [/^Not a folder: /, '目录无效 · '],
  [/^Could not list Git-tracked files: /, '无法列出 Git 已跟踪的文件 · '],
  [/^Could not scan project files: /, '无法扫描项目文件 · '],
  [/^Could not check staged changes: /, '无法检查已暂存的更改 · '],
  [/^Could not preview (uv|Bun) dependencies: /, '无法预览 $1 依赖变更 · '],
  [/^Could not read (uv\.lock|pnpm-lock\.yaml): /, '无法读取 $1 · '],
  [/^Could not read runtime settings: /, '无法读取 Python 版本配置 · '],
  [/^Could not run uv python list: /, '无法运行 uv python list · '],
  [/^Could not read uv Python release data: /, '无法读取 uv 返回的 Python 版本数据 · '],
  [/^(uv|bun|pnpm) is not installed or not on PATH\.$/, '未安装 $1 或在 PATH 中找不到该命令。'],
  [/^No uv\.lock in (.+)\.$/, '未找到 uv.lock · $1'],
  [/^(pnpm outdated|uv python list) timed out after (\d+)s\.$/, '$1 在 $2 秒后超时。'],
  [/^(git commit|uv lock(?: -U)?|uv python list|bun update|pnpm outdated|pnpm install --lockfile-only|(?:bun|pnpm) lock refresh) failed:/, '$1 执行失败 ·'],
]

export function chineseFileError(text: string): string | undefined {
  const suffix = ' (rolled back)'
  const rollback = text.endsWith(suffix) && /^(?:Target files already |Nothing to commit |Could not check staged changes:|git commit failed:)/.test(text)
  const message = rollback ? text.slice(0, -suffix.length) : text
  const match = messages.get(message)
  const rule = match ? undefined : details.find(([pattern]) => pattern.test(message))
  const translated = match ?? (rule && message.replace(...rule))
  if (translated) return rollback ? translated + '（已回滚）' : translated
}
