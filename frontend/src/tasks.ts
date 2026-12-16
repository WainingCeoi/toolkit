import type { ProgressPanelProps, ProgressStatus } from './components/ProgressPanel'
import { documentProgress } from './docProgress'
import { fileProgress } from './fileProgress'
import { magnetProgress } from './magnetProgress'
import { currentJobs, syncMessage, type AnyJob, type TrackedJob } from './jobs'
import type { Translate } from './i18n'
import { isToolSlug, type ToolSlug } from './pages'
import { parseToolSlug } from './tabs'
import type { ToolActivity } from './toolHost'
import type { DocConvertResult, Job, MagnetResult } from './types/api'

export interface Activity extends ToolActivity {
  time: number
}
export interface Task extends Activity {
  slug: ToolSlug
  job?: AnyJob
  progress?: ProgressPanelProps['progress']
}

export function remuxProgress(job: AnyJob, t: Translate) {
  const counts = { pending: 0, running: 0, done: 0, failed: 0, stopped: 0 }
  const rows = job.items.map(item => {
    const unfinished = item.state === 'pending' || item.state === 'running'
    const status = job.state !== 'running' && unfinished ? 'stopped' as const : item.state
    counts[status]++
    return { ...item, status }
  })
  const { running, failed, done, stopped } = counts
  const live = job.state === 'running'
  const status: ProgressStatus = job.state === 'done' && failed
    ? (done ? 'partial' : 'failed') : job.state
  const summary = [
    done + t(' 个成功', ' succeeded'),
    failed && failed + t(' 个失败', ' failed'),
    stopped && stopped + t(' 个未完成', ' unfinished'),
  ].filter(Boolean).join(t('，', ', '))
  const count = (failed + done) + ' / ' + rows.length
  const title = !rows.length ? (live ? t('正在获取文件清单', 'Loading files…') : t('未能获取文件结果', 'File results unavailable')) : live
    ? t(`已处理 ${count} 个文件`, `${count} processed`)
    : (job.state === 'cancelled' ? t('已停止 · ', 'Stopped · ') : job.state === 'failed' ? t('封装中断 · ', 'Remux interrupted · ') : '') + summary
  return { status, title, counts, rows, running }
}

function progressFor(slug: ToolSlug, job: AnyJob, t: Translate): ProgressPanelProps {
  const syncing = syncMessage(job, t)
  if (syncing) return { status: 'running', title: syncing }
  if (job.cancelling && job.state === 'running') return { status: 'running', title: t('正在停止…', 'Stopping…') }
  if (job.state === 'failed') return { status: 'failed', title: t('任务失败', 'Task failed') }
  switch (slug) {
    case 'remux': {
      const { title, status, running } = remuxProgress(job, t)
      return { status, title: running ? title + ' · ' + running + t(' 个封装中', ' running') : title }
    }
    case 'doc-to-pdf':
    case 'doc-to-markdown': return documentProgress(job as Job<DocConvertResult>, t)
    case 'magnet-scraper': return magnetProgress(job as Job<MagnetResult>, t)
    default: return fileProgress(job, t)
  }
}

function subjectFor(job: AnyJob, t: Translate) {
  const names = job.items
  if (names.length) return names[0].name + (names.length === 1 ? '' : t(` 等 ${names.length} 个文件`, ` + ${names.length - 1} more`))
  if (job.state === 'done' && job.result && typeof job.result === 'object') {
    for (const key of ['root', 'dest', 'target'] as const) {
      const value = (job.result as Record<string, unknown>)[key]
      if (typeof value === 'string') return value
    }
  }
}

// Each route presents its latest run. A page can then be waiting for input
// or applying a review, even after its background scan reached a terminal state.
export function workspaceTasks(jobs: Record<string, TrackedJob>, activities: Record<string, Activity>, t: Translate) {
  const byTool = new Map<ToolSlug, Task>()
  for (const [toolPath, job] of currentJobs(jobs)) {
    const slug = parseToolSlug(toolPath)
    if (!slug || !isToolSlug(slug)) continue
    const time = Date.parse(job.created_at) || 0
    const { title, status, progress } = progressFor(slug, job, t)
    byTool.set(slug, { slug, title, status, progress, time, job, subject: subjectFor(job, t) })
  }
  for (const [slug, activity] of Object.entries(activities)) {
    if (isToolSlug(slug) && byTool.get(slug)?.job?.state !== 'running') {
      byTool.set(slug, { slug, ...activity })
    }
  }
  return [...byTool.values()].sort((a, b) => b.time - a.time)
}

export function activeTask(task: Task) {
  return task.status === 'running' || task.status === 'waiting'
}
