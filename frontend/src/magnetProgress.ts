import type { ProgressStatus } from './components/ProgressPanel'
import type { Job, MagnetResult } from './types/api'

interface MagnetProgress {
  title: string
  status: ProgressStatus
  detail?: string
  steps?: string[]
  step?: number
  progress?: { current: number; total: number }
}

const steps = ['查找上次位置', '采集视频页']

export function magnetProgress(job: Job<MagnetResult>): MagnetProgress {
  const { result, state, progress } = job
  if (state === 'failed') return { status: state, title: '采集失败' }
  if (state === 'cancelled') {
    const processed = result && result.cutoff_found !== false
      ? result.successful.length + result.failed.length + (result.duplicate_count ?? 0)
      : 0
    return {
      status: state,
      title: processed ? `已停止 · 已处理 ${processed} 个视频页` : '已停止采集',
      detail: '保留上次观看的位置。',
    }
  }
  if (state === 'running') {
    if (progress?.phase === 'locate') {
      return {
        status: state,
        title: progress.index ? `正在查找第 ${progress.index} 页` : '正在查找上次观看的位置',
        detail: '找到上次观看的视频后停止翻页，最多查找 100 页。',
        steps, step: 0,
      }
    }
    if (progress?.total && progress.current != null) {
      const { current, total, phase } = progress
      const manual = phase === 'manual'
      return {
        status: state,
        title: `已处理 ${current} / ${total} 个视频页`,
        detail: (manual ? '按输入清单采集。' : '已找到上次观看位置。') + '结束后汇总去重结果和失败网址。',
        progress: { current, total },
        steps: manual ? undefined : steps, step: manual ? undefined : 1,
      }
    }
    return { status: state, title: '正在准备采集', detail: job.message }
  }
  if (result.cutoff_found === false) {
    return {
      status: 'failed',
      title: '未找到上次观看的位置',
      detail: '本次没有采集或更新记录，请核对源站、起始页和上次观看的视频网址。',
    }
  }
  if (!result.urls.length) return { status: 'done', title: '没有新增视频', detail: '已到上次观看的位置。' }
  const failed = result.failed.length
  return {
    status: !failed ? 'done' : result.successful.length ? 'partial' : 'failed',
    title: `获得 ${result.successful.length} 条磁链` + (failed ? `，${failed} 页失败` : ''),
    detail: `已处理 ${result.urls.length} 个视频页，移除 ${result.duplicate_count ?? 0} 条重复磁链。`,
  }
}
