import type { IconName } from './components/Icon'
import type { Category } from './types/api'
import type { ToolSlug } from './pages'
import type { Translate } from './i18n'

export const TOOL_GROUPS = ['media', 'documents', 'files', 'network'] as const
export type ToolGroup = (typeof TOOL_GROUPS)[number]
export const GROUP_LABELS = {
  media: ['媒体', 'Media'],
  documents: ['文档', 'Documents'],
  files: ['文件', 'Files'],
  network: ['网络', 'Network'],
} as const

type ToolDetail = {
  title: [string, string]
  shortTitle?: [string, string]
  group: ToolGroup
  icon: IconName
  color: string
  description: [string, string]
}

export const TOOL_DETAILS: Record<ToolSlug, ToolDetail> = {
  remux: {
    title: ['视频重封装', 'Video Remux'], group: 'media', icon: 'film', color: '#7956db',
    description: ['无损重封装并选择音轨和字幕', 'Choose tracks and subtitles without re-encoding'],
  },
  'magnet-scraper': {
    title: ['磁链采集', 'Magnet Scraper'], group: 'media', icon: 'magnet', color: '#db5067',
    description: ['从视频页面提取链接并去重', 'Collect unique magnet links from video pages'],
  },
  'torrent-downloader': {
    title: ['种子下载', 'Torrent Downloader'], group: 'media', icon: 'download', color: '#078e86',
    description: ['选择文件并发送至 BitComet', 'Select files and send them to BitComet'],
  },
  'web-images-to-pdf': {
    title: ['网页图片转 PDF', 'Web Images to PDF'], group: 'documents', icon: 'image', color: '#d36a27',
    description: ['把网页中的图片合成一本 PDF', 'Combine images from a webpage into one PDF'],
  },
  'doc-to-pdf': {
    title: ['Word 转 PDF', 'Word to PDF'], group: 'documents', icon: 'file', color: '#2b66e3',
    description: ['接受修订、移除批注并批量转换', 'Accept changes, remove comments and convert in batches'],
  },
  'doc-to-markdown': {
    shortTitle: ['转 Markdown', 'Doc to Markdown'],
    title: ['文档转 Markdown', 'Doc to Markdown'], group: 'documents', icon: 'markdown', color: '#7852d5',
    description: ['提取 PDF、Office 和图片中的内容', 'Extract content from PDFs, Office files and images'],
  },
  whatsapp: {
    title: ['WhatsApp 导出', 'WhatsApp Export'], group: 'documents', icon: 'chat', color: '#069975',
    description: ['将聊天记录和本地附件打包', 'Export a chat and its local attachments'],
  },
  'file-gatherer': {
    title: ['文件归集', 'File Gatherer'], group: 'files', icon: 'folder', color: '#b37a0e',
    description: ['将子文件夹里的同类文件移到一起', 'Move matching files from subfolders into one folder'],
  },
  'cache-purge': {
    title: ['缓存清理', 'Cache Purge'], group: 'files', icon: 'broom', color: '#00997b',
    description: ['扫描并核对文件，再永久删除', 'Scan and review files before deleting them permanently'],
  },
  'photos-library-filter': {
    title: ['照片图库精简', 'Photos Library Filter'], group: 'files', icon: 'photos', color: '#c35390',
    description: ['保留原片和编辑，制作精简副本', 'Copy originals and edits without the caches'],
  },
  'dep-upgrade': {
    shortTitle: ['依赖升级', 'Dependencies'],
    title: ['依赖升级', 'Dependency Upgrader'], group: 'files', icon: 'package', color: '#4571ac',
    description: ['升级项目依赖和 GitHub Actions', 'Update dependencies and GitHub Actions'],
  },
  subscription: {
    shortTitle: ['优选 IP 订阅', 'IP Subscriptions'],
    title: ['优选 IP 订阅', 'Optimized IP Subscription'], group: 'network', icon: 'globe', color: '#287eca',
    description: ['替换代理地址并生成订阅链接', 'Replace proxy addresses and generate subscription links'],
  },
}

export const toolPath = (slug: ToolSlug) => '/tools/' + slug

// Search both languages, including the server's original command names.
export function enabledTools(categories: Category[], t: Translate) {
  const manifest = new Map(categories.flatMap(category => category.tools.map(tool => [tool.slug, tool] as const)))
  return (Object.keys(TOOL_DETAILS) as ToolSlug[]).filter(slug => manifest.has(slug)).map(slug => {
    const { title, shortTitle, description, group, icon } = TOOL_DETAILS[slug]
    const entry = manifest.get(slug)
    const search = [slug, ...title, ...(shortTitle ?? []), ...description, ...GROUP_LABELS[group], entry?.title, entry?.description].join(' ').toLowerCase()
    return { slug, group, icon, search, title: t(...title), description: t(...description) }
  })
}

export type EnabledTool = ReturnType<typeof enabledTools>[number]
