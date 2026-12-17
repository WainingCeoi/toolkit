import type { ProgressStatus } from './components/ProgressPanel'
import { counted, type Translate } from './i18n'
import type { DepScanResult, GatherResult, Job, PhotoFilterResult, PurgeResult } from './types/api'

export const purgeSteps = (t: Translate) => [
  t('扫描缓存', 'Scan'), t('确认清单', 'Review list'), t('永久删除', 'Delete permanently'),
]
export const depSteps = (t: Translate) => [
  t('扫描清单', 'Scan manifests'), t('核对更新', 'Review updates'), t('应用变更', 'Apply changes'),
]
export const drySteps = (t: Translate) => [
  t('预演计划', 'Plan'), t('预演校验', 'Verify plan'), t('确认写入', 'Confirm write'),
]

interface FileProgress {
  title: string
  status: ProgressStatus
  detail?: string
  steps?: string[]
  step?: number
  progress?: { current: number; total: number }
}

function active(job: Job<unknown>, t: Translate): FileProgress {
  const { phase, current, total } = job.progress ?? {}
  const progress = current != null && total != null && total > 0 ? { current, total } : undefined
  const count = progress ? `${progress.current} / ${progress.total}` : ''
  const status = 'running'
  switch (job.tool) {
    case 'file-gatherer':
      return {
        status, progress, steps: [t('扫描目录', 'Scan folders'), t('移动文件', 'Move files')], step: phase === 'move' ? 1 : 0,
        title: phase !== 'move' ? t('正在扫描子文件夹', 'Scanning subfolders')
          : progress ? t(`移动中 · 已处理 ${count} 个文件`, `Moving files · ${count} processed`) : t('正在移动文件', 'Moving files'),
        detail: phase === 'move'
          ? t('处理数包含移动失败的文件。同名文件自动编号。', 'The count includes failed moves. Duplicate names get a number.')
          : t('扫描结束后会自动移动匹配的文件。', 'Matching files will move automatically after the scan.'),
      }
    case 'cache-purge':
      return {
        status, progress, steps: purgeSteps(t), step: 2,
        title: progress ? t(`清理中 · 已处理 ${count} 个文件`, `Deleting files · ${count} processed`) : t('正在准备清理', 'Preparing cleanup'),
        detail: t('正在永久删除已确认的文件，完成后会列出失败项。', 'Permanently deleting the confirmed files. Any failures will appear in the results.'),
      }
    case 'dep-upgrade':
      return {
        status, progress, steps: depSteps(t), step: 0,
        title: progress ? t(`扫描中 · 已处理 ${count} 份清单`, `Scanning manifests · ${count} processed`) : t('正在检查项目依赖', 'Checking dependencies'),
        detail: job.message.replace(/^Scanning (.+) …$/, t('正在读取 $1', 'Reading $1')) || t('正在查找项目清单。', 'Looking for project manifests.'),
      }
    case 'photos-library-filter': {
      const steps = [t('计划', 'Plan'), t('同步文件', 'Sync files'), t('快照', 'Snapshot'), t('清理目标', 'Clean up'), t('校验', 'Verify')]
      const mirror = { status, steps } as const
      switch (phase) {
        case 'dry-plan':
          return {
            status, steps: drySteps(t), step: 0, title: t('正在制定预演计划', 'Planning the dry run'),
            detail: t('读取源图库并匹配排除规则，不写入目标图库。', 'Checking the source against exclusion rules. The destination stays unchanged.'),
          }
        case 'dry-verify':
          return {
            status, steps: drySteps(t), step: 1, title: t('正在校验预演方案', 'Verifying the plan'),
            detail: t('检查计划是否包含每份原片和编辑记录。', 'Checking that the plan includes every original and its edit history.'),
          }
        case 'plan':
          return {
            ...mirror, step: 0, title: t('正在重新制定同步计划', 'Updating the sync plan'),
            detail: t('以源图库当前的内容为准。', 'Using the current contents of the source library.'),
          }
        case 'copy':
          return {
            ...mirror, step: 1, progress,
            title: progress ? t(`同步中 · 已处理 ${count} 个文件`, `Syncing files · ${count} processed`) : t('正在同步文件', 'Syncing files'),
            detail: t('处理数包含已复制、跳过和失败的文件。', 'The count includes copied, skipped and failed files.'),
          }
        case 'snapshot':
          return {
            ...mirror, step: 2,
            title: progress ? t(`数据库快照 · 第 ${progress.current + 1} / ${progress.total} 个`, `Database snapshot ${progress.current + 1} / ${progress.total}`)
              : t('正在创建数据库快照', 'Creating database snapshots'),
            detail: t('正在将数据库和未合并的更改写入副本。', 'Writing the databases and pending changes to the copy.'),
          }
        case 'delete':
          return {
            ...mirror, step: 3, title: t(`清理目标图库 · 已清理 ${current ?? 0} 项`, `Cleaning up · ${counted(current ?? 0, 'item')} removed`),
            detail: t('只清理目标图库中多余的内容，源图库保持不变。', 'Removing extra files from the destination only. The source stays unchanged.'),
          }
        case 'verify':
          return {
            ...mirror, step: 4, title: t('正在校验精简副本', 'Verifying the copy'),
            detail: t('校验结束前请勿打开副本。', 'Keep the copy closed until verification finishes.'),
          }
      }
    }
  }
  return { status, title: t('正在准备任务', 'Preparing task'), detail: job.message }
}

function photoResult(result: PhotoFilterResult, t: Translate): FileProgress {
  const { verify, errors, dry_run: dry } = result
  const problems = verify.problems.length
  const checked = verify.ran && !errors.length && !problems
  const detail = dry
    ? t(`计划同步 ${result.kept.files} 个文件，排除 ${result.excluded.files} 个文件。尚未写入目标图库。`,
      `${counted(result.kept.files, 'file')} to sync, ${result.excluded.files} excluded. The destination is unchanged.`)
    : t(`已复制 ${result.copied} 个文件，跳过 ${result.skipped} 个未变化的文件。`,
      `Copied ${counted(result.copied, 'file')} and skipped ${counted(result.skipped, 'unchanged file')}.`)
  if (!checked) {
    const skipped = errors.some(error => error.startsWith('delete skipped:'))
    const title = skipped ? t('源图库扫描不完整，已跳过目标清理', 'Source scan incomplete · cleanup skipped')
      : !verify.ran ? t('未完成校验', 'Verification incomplete')
      : problems ? t(`校验发现 ${problems} 个问题`, `Verification found ${counted(problems, 'issue')}`)
      : t(`处理时发生 ${errors.length} 个错误`, `Processing encountered ${counted(errors.length, 'error')}`)
    return { status: 'partial', title, detail }
  }
  return { status: 'done', title: dry ? t('预演通过', 'Dry run passed') : t('副本已生成，校验通过', 'Copy created and verified'), detail }
}

// Both the task list and the tool page use counts reported by the same worker.
export function fileProgress(job: Job<unknown>, t: Translate): FileProgress {
  if (job.state === 'running') return active(job, t)
  if (job.state === 'failed') return { status: 'failed', title: t('任务失败', 'Task failed') }
  const cancelled = job.state === 'cancelled'
  if (cancelled && !job.result) return { status: 'cancelled', title: t('任务已停止', 'Task stopped') }
  switch (job.tool) {
    case 'cache-purge':
    case 'file-gatherer': {
      const result = job.result as PurgeResult | GatherResult
      const moving = 'moved' in result
      const succeeded = moving ? result.moved.length : result.deleted.length
      const failed = result.failed.length
      const scanErrors = moving && result.scan_errors.length
      const summary = t(`已${moving ? '移动' : '删除'} ${succeeded} 个文件`, `${counted(succeeded, 'file')} ${moving ? 'moved' : 'deleted'}`)
        + (failed ? t(`，${failed} 个失败`, `, ${failed} failed`) : '')
      return {
        status: cancelled ? 'cancelled' : failed || scanErrors ? 'partial' : 'done',
        title: cancelled ? t('已停止 · ', 'Stopped · ') + summary : succeeded || failed ? summary : t('没有找到匹配文件', 'No matching files found'),
        detail: scanErrors ? t(`有 ${scanErrors} 个位置未能扫描，请检查访问权限。`, `Could not scan ${counted(scanErrors, 'location')}. Check access permissions.`)
          : cancelled ? (moving ? t('已移动的文件保留在目标目录。', 'Moved files remain in the destination.') : t('已删除的文件无法恢复。', 'Deleted files cannot be recovered.'))
          : moving ? t('目标目录', 'Destination') + ' · ' + result.target : t('再次清理前需要重新扫描。', 'Scan again before the next cleanup.'),
      }
    }
    case 'photos-library-filter': {
      const result = job.result as PhotoFilterResult
      if (!cancelled) return photoResult(result, t)
      return {
        status: 'cancelled', title: result.dry_run ? t('已停止预演', 'Dry run stopped') : t('已停止写入', 'Sync stopped'),
        detail: result.dry_run ? t('未写入目标图库。', 'The destination is unchanged.')
          : t('保留已写入的内容，请重新预演并校验副本。', 'Written files remain in place. Run another preview and verify the copy.'),
      }
    }
    case 'dep-upgrade': {
      if (cancelled) return { status: 'cancelled', title: t('已停止扫描', 'Scan stopped'), detail: t('已刷新的 pnpm 锁文件可能保留。', 'Changes to pnpm lockfiles may remain.') }
      const { targets, total_bumps: count } = job.result as DepScanResult
      const incomplete = targets.filter(target => target.error || target.warnings?.length).length
      return {
        status: count ? 'waiting' : incomplete ? 'partial' : 'done',
        title: count ? t(`扫描了 ${targets.length} 份清单，待核对 ${count} 项更新`, `${counted(targets.length, 'manifest')} scanned · ${counted(count, 'update')} to review`)
          : incomplete ? t('部分版本未能检查', 'Some versions could not be checked')
          : targets.length ? t('依赖已是最新版本', 'Dependencies are up to date') : t('没有找到项目清单', 'No project manifests found'),
        detail: incomplete ? t(`有 ${incomplete} 份清单未能完整检查，请查看详情。`, `Review errors or skipped checks in ${counted(incomplete, 'manifest')}.`)
          : count ? t('应用前请检查版本变化和 Git 设置。共享的锁文件可能随项目一起更新。', 'Review version changes and Git settings before applying. Shared lockfiles may also change.') : undefined,
        steps: count ? depSteps(t) : undefined, step: 1,
      }
    }
  }
  return { status: job.state, title: cancelled ? t('已停止', 'Stopped') : t('已完成', 'Completed') }
}
