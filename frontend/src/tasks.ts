import type { ProgressPanelProps, ProgressStatus } from './components/ProgressPanel'
import { documentProgress } from './docProgress'
import { fileProgress } from './fileProgress'
import { magnetProgress } from './magnetProgress'
import { currentJobs, type AnyJob, type TrackedJob } from './jobs'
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

export function remuxProgress(job: AnyJob) {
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
  const summary = [done + ' 个成功', failed && failed + ' 个失败', stopped && stopped + ' 个未完成'].filter(Boolean).join('，')
  const title = !rows.length ? (live ? '正在获取文件清单' : '未能获取文件结果') : live
    ? '已处理 ' + (failed + done) + ' / ' + rows.length + ' 个文件'
    : (job.state === 'cancelled' ? '已停止 · ' : job.state === 'failed' ? '封装中断 · ' : '') + summary
  return { status, title, counts, rows, running }
}

function progressFor(slug: ToolSlug, job: AnyJob): ProgressPanelProps {
  if (job.syncMessage) return { status: 'running', title: job.syncMessage }
  if (job.cancelling && job.state === 'running') return { status: 'running', title: '正在停止…' }
  if (job.state === 'failed') return { status: 'failed', title: '任务失败', detail: job.error }
  switch (slug) {
    case 'remux': {
      const { title, status, running } = remuxProgress(job)
      return { status, title: running ? title + ' · ' + running + ' 个封装中' : title }
    }
    case 'doc-to-pdf':
    case 'doc-to-markdown': return documentProgress(job as Job<DocConvertResult>)
    case 'magnet-scraper': return magnetProgress(job as Job<MagnetResult>)
    default: return fileProgress(job)
  }
}

function subjectFor(job: AnyJob) {
  const names = job.items
  if (names.length) return names[0].name + (names.length === 1 ? '' : ' 等 ' + names.length + ' 个文件')
  if (job.state === 'done' && job.result && typeof job.result === 'object') {
    for (const key of ['root', 'dest', 'target'] as const) {
      const value = (job.result as Record<string, unknown>)[key]
      if (typeof value === 'string') return value
    }
  }
}

// Each route presents its latest run. A page can then be waiting for input
// or applying a review, even after its background scan reached a terminal state.
export function workspaceTasks(jobs: Record<string, TrackedJob>, activities: Record<string, Activity>) {
  const byTool = new Map<ToolSlug, Task>()
  for (const [toolPath, job] of currentJobs(jobs)) {
    const slug = parseToolSlug(toolPath)
    if (!slug || !isToolSlug(slug)) continue
    const time = Date.parse(job.created_at) || 0
    const { title, status, progress } = progressFor(slug, job)
    byTool.set(slug, { slug, title, status, progress, time, job, subject: subjectFor(job) })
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
