import type { IconName } from './components/Icon'
import type { Category } from './types/api'
import type { ToolSlug } from './pages'

export const TOOL_GROUPS = ['媒体', '文档', '文件', '网络'] as const
export type ToolGroup = (typeof TOOL_GROUPS)[number]

type ToolDetail = {
  title: string
  group: ToolGroup
  icon: IconName
  color: string
  description: string
}

export const TOOL_DETAILS: Record<ToolSlug, ToolDetail> = {
  remux: {
    title: '视频重封装', group: '媒体', icon: 'film', color: '#7956db',
    description: '无损重封装并选择音轨和字幕',
  },
  'magnet-scraper': {
    title: '磁链采集', group: '媒体', icon: 'magnet', color: '#db5067',
    description: '从视频页面提取链接并去重',
  },
  'torrent-downloader': {
    title: '种子下载', group: '媒体', icon: 'download', color: '#078e86',
    description: '选择文件并发送至 BitComet',
  },
  'web-images-to-pdf': {
    title: '网页图片转 PDF', group: '文档', icon: 'image', color: '#d36a27',
    description: '把网页中的图片合成一本 PDF',
  },
  'doc-to-pdf': {
    title: 'Word 转 PDF', group: '文档', icon: 'file', color: '#2b66e3',
    description: '接受修订、移除批注并批量转换',
  },
  'doc-to-markdown': {
    title: '文档转 Markdown', group: '文档', icon: 'markdown', color: '#7852d5',
    description: '提取 PDF、Office 和图片中的内容',
  },
  whatsapp: {
    title: 'WhatsApp 导出', group: '文档', icon: 'chat', color: '#069975',
    description: '将聊天记录和本地附件打包',
  },
  'file-gatherer': {
    title: '文件归集', group: '文件', icon: 'folder', color: '#b37a0e',
    description: '将子文件夹里的同类文件移到一起',
  },
  'cache-purge': {
    title: '缓存清理', group: '文件', icon: 'broom', color: '#00997b',
    description: '扫描并核对文件，再永久删除',
  },
  'photos-library-filter': {
    title: '照片图库精简', group: '文件', icon: 'photos', color: '#c35390',
    description: '保留原片和编辑，制作精简副本',
  },
  'dep-upgrade': {
    title: '依赖升级', group: '文件', icon: 'package', color: '#4571ac',
    description: '检查项目依赖并应用更新',
  },
  subscription: {
    title: '优选 IP 订阅', group: '网络', icon: 'globe', color: '#287eca',
    description: '替换代理地址并生成订阅链接',
  },
}

export const toolPath = (slug: ToolSlug) => '/tools/' + slug

// The server manifest determines which tools are enabled. Retain its English search terms.
export function enabledTools(categories: Category[]) {
  const manifest = new Map(categories.flatMap(category => category.tools.map(tool => [tool.slug, tool] as const)))
  return (Object.keys(TOOL_DETAILS) as ToolSlug[]).filter(slug => manifest.has(slug)).map(slug => {
    const tool = TOOL_DETAILS[slug]
    const entry = manifest.get(slug)
    const search = [slug, tool.title, tool.description, tool.group, entry?.title, entry?.description].join(' ').toLowerCase()
    return { ...tool, slug, search }
  })
}

export type EnabledTool = ReturnType<typeof enabledTools>[number]
