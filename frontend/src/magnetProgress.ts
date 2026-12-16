import type { ProgressStatus } from './components/ProgressPanel'
import { counted, type Translate } from './i18n'
import type { Job, MagnetResult } from './types/api'

interface MagnetProgress {
  title: string
  status: ProgressStatus
  detail?: string
  steps?: string[]
  step?: number
  progress?: { current: number; total: number }
}

export function magnetProgress(job: Job<MagnetResult>, t: Translate): MagnetProgress {
  const { result, state, progress } = job
  if (state === 'failed') return { status: state, title: t('采集失败', 'Collection failed') }
  if (state === 'cancelled') {
    const processed = result && result.cutoff_found !== false
      ? result.successful.length + result.failed.length + (result.duplicate_count ?? 0)
      : 0
    return {
      status: state,
      title: processed
        ? t(`已停止 · 已处理 ${processed} 个视频页`, `Stopped · ${counted(processed, 'page')} processed`)
        : t('已停止采集', 'Collection stopped'),
      detail: t('保留上次观看的位置。', 'Your last watched video is unchanged.'),
    }
  }
  if (state === 'running') {
    const steps = [t('查找上次位置', 'Find last watched video'), t('采集视频页', 'Collect links')]
    if (progress?.phase === 'locate') {
      return {
        status: state,
        title: progress.index
          ? t(`正在查找第 ${progress.index} 页`, `Searching page ${progress.index}`)
          : t('正在查找上次观看的位置', 'Looking for your last watched video'),
        detail: t('找到上次观看的视频后停止翻页，最多查找 100 页。', 'The search stops at your last watched video or after 100 pages.'),
        steps, step: 0,
      }
    }
    if (progress?.total && progress.current != null) {
      const { current, total, phase } = progress
      const manual = phase === 'manual'
      return {
        status: state,
        title: t(`已处理 ${current} / ${total} 个视频页`, `Processed ${current} / ${total} video pages`),
        detail: (manual ? t('按输入清单采集。', 'Using your URL list. ') : t('已找到上次观看位置。', 'Found your last watched video. '))
          + t('结束后汇总去重结果和失败网址。', 'Results will show unique links and failed URLs.'),
        progress: { current, total },
        steps: manual ? undefined : steps, step: manual ? undefined : 1,
      }
    }
    return { status: state, title: t('正在准备采集', 'Preparing to collect links') }
  }
  if (result.cutoff_found === false) {
    return {
      status: 'failed',
      title: t('未找到上次观看的位置', 'Last watched video not found'),
      detail: t('本次没有采集或更新记录，请核对源站、起始页和上次观看的视频网址。',
        'No links were collected or settings changed. Check the source website, start page and last watched video URL.'),
    }
  }
  if (!result.urls.length) return {
    status: 'done', title: t('没有新增视频', 'No new videos'),
    detail: t('已到上次观看的位置。', 'Reached your last watched video.'),
  }
  const failed = result.failed.length
  const found = result.successful.length
  const duplicates = result.duplicate_count ?? 0
  return {
    status: !failed ? 'done' : found ? 'partial' : 'failed',
    title: t(`获得 ${found} 条磁链`, `Found ${counted(found, 'magnet link')}`) + (failed ? t(`，${failed} 页失败`, ` · ${counted(failed, 'page')} failed`) : ''),
    detail: t(`已处理 ${result.urls.length} 个视频页，移除 ${duplicates} 条重复磁链。`,
      `Processed ${counted(result.urls.length, 'page')} and removed ${counted(duplicates, 'duplicate')}.`),
  }
}
