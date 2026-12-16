// Torrent Downloader pure helpers, kept out of the page module for Fast Refresh.

import { ApiError } from './api'
import type { Translate } from './i18n'
import type { TorrentFileRow, TorrentResolve } from './types/api'

const SIZED_CATEGORIES = new Set(['video', 'audio'])

// Mirrors DEFAULT_SAVE_DIR in the backend; update both.
export const DEFAULT_SAVE_DIR = '~/Downloads'

export function categoryLabels(t: Translate) {
  return new Map([
    ['video', t('视频', 'Video')],
    ['audio', t('音频', 'Audio')],
    ['image', t('图片', 'Images')],
    ['subtitle', t('字幕', 'Subtitles')],
    ['document', t('文档', 'Documents')],
    ['archive', t('压缩包', 'Archives')],
    ['other', t('其他', 'Other')],
  ])
}

const torrentErrors = new Map([
  ['Could not switch BitComet devices.', '无法切换 BitComet 设备。'],
  ['Connection test failed.', '连接测试失败。'],
  ['Could not resolve the magnet link.', '磁链解析失败。'],
  ['No file list received. Try resolving this magnet link again later.', '未收到可用的文件列表，请稍后重新解析磁链。'],
  ['Could not load the file list.', '无法获取文件列表。'],
  ['BitComet did not accept this task.', 'BitComet 未接受此任务。'],
  ['BitComet could not discard this task.', 'BitComet 未能丢弃此任务。'],
  ['No such device.', '找不到此设备。'],
  ['Enter the address of the BitComet to connect to.', '请填写 BitComet 的地址。'],
  ['A remote BitComet needs the Web UI username and password it is configured with.', '请填写远程 BitComet 的 Web UI 用户名和密码。'],
  ['Leave the username and password out of the address; there are fields for them.', '请将用户名和密码填入各自的输入框，不要写在地址中。'],
  ['BitComet no longer has this torrent.', '该种子已不在 BitComet 中。'],
  ['BitComet did not answer the login in time', 'BitComet 登录超时。'],
  ['Choose a folder on that device to download into.', '请选择目标设备上的下载目录。'],
  ['Provide a magnet link or a .torrent file.', '请填写磁链或添加种子文件。'],
  ['Unknown torrent.', '找不到此种子。'],
])

// Match service diagnostics at render time, retaining the device name and URL.
export function chineseTorrentError(message: string): string {
  const access = '请在 BitComet 的「选项 → 远程访问」中启用手机应用和 Web UI 两项访问，并设置用户名和密码。'
  if (message.startsWith("BitComet's settings could not be read.")) {
    return '无法读取 BitComet 设置。请从 https://www.bitcomet.com/ 安装后重启后台服务。' + access
  }
  const down = /^(.+) is not answering at (.+?)\. (Start it|Check that)/.exec(message)
  if (down) {
    const action = down[3] === 'Start it' ? '请启动 BitComet。' + access
      : '请确认设备已唤醒、BitComet 正在运行，并允许局域网远程访问。'
    return `${down[1]}（${down[2]}）没有响应。${action}`
  }
  if (message.includes(' is not a Web UI address')) return '请使用 http:// 或 https:// 的 Web UI 地址。'
  if (message.includes(' has no usable port:')) return '端口无效，请核对设备地址。'
  if (message.endsWith(' does not name a host.')) return '请填写有效的主机名或 IP 地址。'
  if (message.includes(' is a path on this Mac.')) return '请选择目标设备上的目录或填写远程完整路径。'
  if (message.includes(' is not a full path.')) return '请选择本机目录或填写完整路径。'
  return torrentErrors.get(message) ?? message
    .replace(/^BitComet is not reachable at /, '无法连接 BitComet · ')
    .replace(/^BitComet rejected /, 'BitComet 拒绝请求 · ')
    .replace(/^Could not read that .torrent: /, '无法读取种子文件 · ')
    .replace(/^cannot create the save folder /, '无法创建保存目录 · ')
}

export const MB = 1024 * 1024

/** 1-based indices to download: in a ticked category, and big enough. */
export function applyFilter(
  files: TorrentFileRow[],
  categories: Set<string>,
  minBytes: number,
): number[] {
  return files
    .filter((f) => {
      if (!categories.has(f.category)) return false
      if (SIZED_CATEGORIES.has(f.category) && f.size < minBytes) return false
      return true
    })
    .map((f) => f.index)
}

// Keeps head and tail: the extension and episode tag at the end are what distinguish rows.
export function truncateMiddle(text: string, max = 44): string {
  // Below 5 there is nothing meaningful around the ellipsis.
  if (max < 5 || text.length <= max) return text
  const head = Math.ceil((max - 1) / 2)
  const tail = max - 1 - head
  return `${text.slice(0, head)}…${text.slice(text.length - tail)}`
}

// Minimal magnet (no trackers) for a torrent known only by infohash.
export function magnetLink(infohash: string, name?: string | null): string {
  const dn = name ? `&dn=${encodeURIComponent(name)}` : ''
  return `magnet:?xt=urn:btih:${infohash}${dn}`
}

// Keeps `window` items in flight; rejections are swallowed, the caller's callback reports them.
export async function windowedRun<T>(
  items: readonly T[],
  run: (item: T) => Promise<void>,
  window: number,
): Promise<void> {
  const pending = [...items]
  const total = pending.length
  if (total === 0) return
  let inFlight = 0
  let settled = 0
  await new Promise<void>((resolve) => {
    const launch = () => {
      while (inFlight < window && pending.length > 0) {
        const item = pending.shift()!
        inFlight += 1
        void run(item)
          .catch(() => undefined)
          .finally(() => {
            inFlight -= 1
            settled += 1
            if (pending.length > 0) launch()
            if (settled === total) resolve()
          })
      }
    }
    launch()
  })
}

// 503 (BitComet did not answer) and network failures are transient; a resend is idempotent.
export function retryableSend(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status === 503
}

export function parseMagnetLines(raw: string): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const line of raw.split('\n')) {
    const trimmed = line.trim()
    if (trimmed && !seen.has(trimmed)) {
      seen.add(trimmed)
      out.push(trimmed)
    }
  }
  return out
}

export function addTorrent(list: TorrentResolve[], t: TorrentResolve): TorrentResolve[] {
  return list.some((x) => x.infohash === t.infohash) ? list : [...list, t]
}

export function updateTorrent(
  list: TorrentResolve[],
  t: TorrentResolve,
): TorrentResolve[] {
  return list.map((x) => (x.infohash === t.infohash ? t : x))
}

export function selectionFor(
  t: TorrentResolve,
  categories: Set<string>,
  minBytes: number,
  overrides: ReadonlyMap<number, boolean>,
): Set<number> {
  const rule = new Set(applyFilter(t.files, categories, minBytes))
  const out = new Set<number>()
  for (const file of t.files) {
    if (overrides.get(file.index) ?? rule.has(file.index)) out.add(file.index)
  }
  return out
}

export function ruleKey(infohash: string, categories: Set<string>, minMb: number): string {
  return JSON.stringify([infohash, [...categories].sort(), minMb])
}

const NO_OVERRIDES: ReadonlyMap<number, boolean> = new Map()

/** The shared filter plus the per-torrent ticks made under it. */
export interface SelectionRules {
  overrides: ReadonlyMap<string, { key: string; map: ReadonlyMap<number, boolean> }>
  categories: Set<string>
  minMb: number
}

/** One torrent's tick list; ticks made under an older filter are ignored. */
export function selectionUnder(t: TorrentResolve, rules: SelectionRules): Set<number> {
  const entry = rules.overrides.get(t.infohash)
  const key = ruleKey(t.infohash, rules.categories, rules.minMb)
  const active = entry && entry.key === key ? entry.map : NO_OVERRIDES
  return selectionFor(t, rules.categories, rules.minMb * MB, active)
}
