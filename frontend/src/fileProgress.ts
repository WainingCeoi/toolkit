import type { ProgressStatus } from './components/ProgressPanel'
import type { DepScanResult, GatherResult, Job, PhotoFilterResult, PurgeResult } from './types/api'

export const PURGE_STEPS = ['扫描缓存', '确认清单', '永久删除']
export const DEP_STEPS = ['扫描清单', '核对更新', '应用变更']
export const DRY_STEPS = ['预演计划', '预演校验', '确认写入']
const MIRROR_STEPS = ['计划', '同步文件', '快照', '清理目标', '校验']

interface FileProgress {
  title: string
  status: ProgressStatus
  detail?: string
  steps?: string[]
  step?: number
  progress?: { current: number; total: number }
}

function active(job: Job<unknown>): FileProgress {
  const { phase, current, total } = job.progress ?? {}
  const progress = current != null && total != null && total > 0 ? { current, total } : undefined
  const count = progress ? ` · 已处理 ${progress.current} / ${progress.total}` : ''
  const status = 'running'
  switch (job.tool) {
    case 'file-gatherer':
      return {
        status, progress, steps: ['扫描目录', '移动文件'], step: phase === 'move' ? 1 : 0,
        title: phase === 'move' ? (progress ? `移动中${count} 个文件` : '正在移动文件') : '正在扫描子文件夹',
        detail: phase === 'move'
          ? '处理数包含移动失败的文件。同名文件自动编号。'
          : '扫描结束后会自动移动匹配的文件。',
      }
    case 'cache-purge':
      return {
        status, progress, steps: PURGE_STEPS, step: 2,
        title: progress ? `清理中${count} 个文件` : '正在准备清理',
        detail: '正在永久删除已确认的文件，完成后会列出失败项。',
      }
    case 'dep-upgrade':
      return {
        status, progress, steps: DEP_STEPS, step: 0,
        title: progress ? `扫描中${count} 份清单` : '正在检查项目依赖',
        detail: job.message.replace(/^Scanning (.+) …$/, '正在读取 $1') || '正在查找项目清单。',
      }
    case 'photos-library-filter': {
      const mirror = { status, steps: MIRROR_STEPS } as const
      switch (phase) {
        case 'dry-plan':
          return { status, steps: DRY_STEPS, step: 0, title: '正在制定预演计划', detail: '读取源图库并匹配排除规则，不写入目标图库。' }
        case 'dry-verify':
          return { status, steps: DRY_STEPS, step: 1, title: '正在校验预演方案', detail: '检查计划是否包含每份原片和编辑记录。' }
        case 'plan':
          return { ...mirror, step: 0, title: '正在重新制定同步计划', detail: '以源图库当前的内容为准。' }
        case 'copy':
          return { ...mirror, step: 1, progress, title: progress ? `同步中${count} 个文件` : '正在同步文件', detail: '处理数包含已复制、跳过和失败的文件。' }
        case 'snapshot':
          return {
            ...mirror, step: 2,
            title: progress ? `数据库快照 · 第 ${progress.current + 1} / ${progress.total} 个` : '正在创建数据库快照',
            detail: '正在将数据库和未合并的更改写入副本。',
          }
        case 'delete':
          return { ...mirror, step: 3, title: `清理目标图库 · 已清理 ${current ?? 0} 项`, detail: '只清理目标图库中多余的内容，源图库保持不变。' }
        case 'verify':
          return { ...mirror, step: 4, title: '正在校验精简副本', detail: '校验结束前请勿打开副本。' }
      }
    }
  }
  return { status, title: '正在准备任务', detail: job.message }
}

function photoResult(result: PhotoFilterResult): FileProgress {
  const { verify, errors, dry_run: dry } = result
  const problems = verify.problems.length
  const checked = verify.ran && !errors.length && !problems
  const detail = dry
    ? `计划同步 ${result.kept.files} 个文件，排除 ${result.excluded.files} 个文件。尚未写入目标图库。`
    : `已复制 ${result.copied} 个文件，跳过 ${result.skipped} 个未变化的文件。`
  if (!checked) {
    const skipped = errors.some(error => error.startsWith('delete skipped:'))
    const title = skipped ? '源图库扫描不完整，已跳过目标清理'
      : !verify.ran ? '未完成校验'
      : problems ? `校验发现 ${problems} 个问题` : `处理时发生 ${errors.length} 个错误`
    return { status: 'partial', title, detail }
  }
  return { status: 'done', title: dry ? '预演通过' : '副本已生成，校验通过', detail }
}

// Both the task list and the tool page use counts reported by the same worker.
export function fileProgress(job: Job<unknown>): FileProgress {
  if (job.state === 'running') return active(job)
  if (job.state === 'failed') return { status: 'failed', title: '任务失败', detail: job.error }
  const cancelled = job.state === 'cancelled'
  if (cancelled && !job.result) return { status: 'cancelled', title: '任务已停止' }
  switch (job.tool) {
    case 'cache-purge':
    case 'file-gatherer': {
      const result = job.result as PurgeResult | GatherResult
      const moving = 'moved' in result
      const succeeded = moving ? result.moved.length : result.deleted.length
      const failed = result.failed.length
      const scanErrors = moving && result.scan_errors.length
      const verb = moving ? '移动' : '删除'
      const summary = `已${verb} ${succeeded} 个文件` + (failed ? `，${failed} 个失败` : '')
      return {
        status: cancelled ? 'cancelled' : failed || scanErrors ? 'partial' : 'done',
        title: cancelled ? '已停止 · ' + summary : succeeded || failed ? summary : '没有找到匹配文件',
        detail: scanErrors ? `有 ${scanErrors} 个位置未能扫描，请检查访问权限。`
          : cancelled ? (moving ? '已移动的文件保留在目标目录。' : '已删除的文件无法恢复。')
          : moving ? `目标目录 · ${result.target}` : '再次清理前需要重新扫描。',
      }
    }
    case 'photos-library-filter': {
      const result = job.result as PhotoFilterResult
      if (!cancelled) return photoResult(result)
      return {
        status: 'cancelled', title: result.dry_run ? '已停止预演' : '已停止写入',
        detail: result.dry_run ? '未写入目标图库。' : '保留已写入的内容，请重新预演并校验副本。',
      }
    }
    case 'dep-upgrade': {
      if (cancelled) return { status: 'cancelled', title: '已停止扫描', detail: '已刷新的 pnpm 锁文件可能保留。' }
      const { targets, total_bumps: count } = job.result as DepScanResult
      const errors = targets.filter(t => t.error).length
      return {
        status: count ? 'waiting' : errors ? 'partial' : 'done',
        title: count ? `扫描了 ${targets.length} 份清单，待核对 ${count} 项更新`
          : errors ? '部分清单未能扫描' : targets.length ? '依赖已是最新版本' : '没有找到项目清单',
        detail: errors ? `${errors} 份清单有错误，请先核对详情。` : count ? '确认后将整批应用，请先检查版本变化和 Git 设置。' : undefined,
        steps: count ? DEP_STEPS : undefined, step: 1,
      }
    }
  }
  return { status: job.state, title: cancelled ? '已停止' : '已完成' }
}
