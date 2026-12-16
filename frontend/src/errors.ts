import { chineseFileError } from './fileErrors'

// Translate known service messages at display time. Keep technical details intact.
const messages = new Map([
  ['Failed to fetch', '无法连接服务，请检查 Toolkit 是否正在运行。'],
  ['Load failed', '无法连接服务，请检查 Toolkit 是否正在运行。'],
  ['NetworkError when attempting to fetch resource.', '无法连接服务，请检查 Toolkit 是否正在运行。'],
  ['Folder not found.', '找不到目录，请检查路径。'],
  ['Source folder not found.', '找不到源目录，请检查路径。'],
  ['Folder not found — use an absolute path (e.g. ~/Movies).', '找不到目录，请使用绝对路径，例如 ~/Movies。'],
  ['Unknown job id.', '找不到此任务，请检查任务是否已过期。'],
  ['This job is no longer available.', '任务记录已过期，请核对输出后再开始新任务。'],
  ['Unknown or expired artifact.', '文件不存在或已过期，请重新生成。'],
  ['The job service is shutting down.', '任务服务正在关闭。'],
  ['The job service is busy. Try again shortly.', '任务服务繁忙，请稍后重试。'],
  ['Add a source website in Settings before using Automatic mode.', '请先在采集设置中填写源站网址。'],
  ['Add a last watched video URL in Settings before using Automatic mode.', '请先在采集设置中填写上次观看的视频网址。'],
  ['Subtitle folder not found — use an absolute path.', '找不到字幕目录，请使用绝对路径。'],
  ['Please select at least one video.', '请至少选择一个视频。'],
  ['Use an absolute output folder path.', '请填写输出目录的绝对路径。'],
  ['ffmpeg not found on PATH. Install it (e.g. `brew install ffmpeg`).', '未找到 FFmpeg，请使用 brew install ffmpeg 安装。'],
  ['Audio track indices must be integers, e.g. 0,1', '音轨编号须为整数，例如 0,1。'],
  ['Select at least one video, audio, or subtitle track.', '请至少选择一条视频、音频或字幕轨道。'],
  ['Inputs must be local file paths, not URLs.', '请使用本地文件路径。'],
  ['Please select at least one file first.', '请至少选择一个文件。'],
  ['Please select at least one Word (.docx) file first.', '请至少选择一份 Word 文档（.docx）。'],
  ['Only Word (.docx) files are supported.', '仅支持 Word 文档（.docx）。'],
  ['Missing required tool: LibreOffice (`brew install --cask libreoffice`).', '未找到 LibreOffice，请使用 brew install --cask libreoffice 安装。'],
  ['MinerU is missing. Run `make dev` from the project root to reinstall the locked dependencies.',
    '未找到 MinerU，请在项目根目录运行 make dev 重新安装项目依赖。'],
  ['A browser session is already open.', '已有一个浏览器会话，请先完成采集或关闭窗口。'],
  ['No browser session is open.', '尚未打开浏览器，请先在 Chrome 中打开网页。'],
  ['No images found on the page (selector `img[class*=bi]`). Make sure every page finished loading before capturing.',
    '页面中没有找到符合条件的图片。请等所有图片加载完再采集。'],
  ['Unable to read the local WhatsApp database. Check that WhatsApp for Mac has synced and Toolkit has permission to access its files.',
    '无法读取本机 WhatsApp 数据库。请检查 Mac 上的 WhatsApp 是否已完成同步，并确认 Toolkit 有权访问相关文件。'],
  ['Unable to create the ZIP. Check disk space and media file access on the Toolkit Mac.',
    '无法创建 ZIP，请检查运行 Toolkit 的 Mac 上的磁盘空间和媒体文件访问权限。'],
])

const details: [RegExp, string][] = [
  [/^Cannot read the source folder: /, '无法读取源目录 · '],
  [/^Cannot read the subtitle folder: /, '无法读取字幕目录 · '],
  [/^Not a file on this machine: /, '找不到本地文件 · '],
  [/^Cannot create the output folder: /, '无法创建输出目录 · '],
  [/^The output folder resolves to a source file's location — remuxing would overwrite the input \((.+)\)\. Choose a different output folder\.$/, '输出会覆盖源文件「$1」，请更换输出目录。'],
  [/^Two selected videos share the output name '(.+)'\. Remux them separately or rename one\.$/, '两个文件的输出名称都是「$1」，请分批处理或更改文件名。'],
  [/^WhatsApp chat (.+) could not be found\.$/, '找不到 WhatsApp 会话 · $1'],
  [/^Upload too large \(limit (\d+) MB total\)\.$/, '上传文件总大小不能超过 $1 MB。'],
  [/^Unsupported file type: (.+)\. Accepted: /, '不支持的文件类型 · $1。支持的格式为 '],
  [/^Could not open browser: /, '无法打开浏览器 · '],
  [/^Capture failed: /, '采集失败 · '],
]

export function chineseError(message: string): string {
  const text = message.replace(/^(?:❌|⌛|⏳)\s*/, '')
  const match = messages.get(text) ?? chineseFileError(text)
  if (match) return match
  const rule = details.find(([pattern]) => pattern.test(text))
  return rule ? text.replace(...rule) : message
}
