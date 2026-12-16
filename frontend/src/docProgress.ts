import { counted, type Translate } from './i18n'
import type { ProgressStatus } from './components/ProgressPanel'
import type { DocConvertResult, Job, JobItemState } from './types/api'

type DocumentState = JobItemState | 'batch' | 'passed' | 'unfinished'

// Keep upload indices even when cleaning errors shrink the next phase.
export function documentState(job: Job<unknown>, i: number): DocumentState {
  const { phase, index } = job.progress ?? {}
  const { state } = job.items[i]
  if (state === 'failed' || state === 'done') return state
  if (job.state !== 'running') return 'unfinished'
  if (phase === 'batch') return 'batch'
  if (phase === 'finish') return job.cancelling ? 'unfinished' : 'passed'
  if (index == null || index < i) return 'pending'
  return i === index ? 'running' : 'passed'
}

interface DocumentProgress {
  status: ProgressStatus
  title: string
  detail?: string
  steps?: string[]
  step?: number
}

export function documentProgress(job: Job<DocConvertResult>, t: Translate): DocumentProgress {
  const { state, progress, items, result } = job
  const word = job.tool === 'doc-to-pdf'
  if (state === 'failed') return { status: state, title: t('转换未完成', 'Conversion failed') }
  if (state !== 'running') {
    const done = result?.done.length ?? 0
    const failed = result?.failed.length ?? 0
    const left = items.length - done - failed
    const summary = [
      done && t(`${done} 份成功`, `${done} succeeded`),
      failed && t(`${failed} 份失败`, `${failed} failed`),
      left > 0 && t(`${left} 份未完成`, `${left} unfinished`),
    ].filter(Boolean).join(t('，', ', '))
    const stopped = state === 'cancelled'
    return {
      status: stopped ? state : failed ? (done ? 'partial' : 'failed') : 'done',
      title: stopped ? t('已停止 · ', 'Stopped · ') + (summary || t('未开始转换', 'Conversion had not started'))
        : summary || t('转换已结束', 'Conversion finished'),
      detail: !result?.artifact_id
        ? t('本批没有可下载的结果，原文件保持不变。', 'No files are available for download. The originals are unchanged.')
        : word
          ? t('converted_pdfs.zip · 包含成功转换的 PDF', 'converted_pdfs.zip · Converted PDFs')
          : t('markdown.zip · 包含 Markdown 文件和提取的图片等资源', 'markdown.zip · Markdown files, images, and other extracted assets'),
    }
  }

  const { phase, index, current, total } = progress ?? {}
  const file = index === undefined ? '' : items[index]?.name ?? ''
  const pdfSteps = [t('清理修订和批注', 'Clean documents'), t('批量转换', 'Convert batch'), t('打包 PDF', 'Create ZIP')]
  const nth = t(`第 ${current} / ${total} 份`, `${current} / ${total}`)
  const running = { status: 'running' } as const
  switch (phase) {
    case 'lock':
      return {
        ...running, title: t('等待 LibreOffice', 'Waiting for LibreOffice'),
        detail: t('转换服务空闲后将自动开始。', 'Conversion will start when LibreOffice is available.'),
      }
    case 'clean':
      return {
        ...running, title: t('正在清理 · ', 'Cleaning · ') + nth,
        detail: file + t(' · 接受修订并移除批注', ' · Accepting changes and removing comments'),
        steps: pdfSteps, step: 0,
      }
    case 'batch':
      return {
        ...running,
        title: t(`正在批量转换 ${total} 份文档`, `Converting ${counted(total ?? items.length, 'document')}`),
        detail: t('LibreOffice 正在处理整批文档，完成后会自动打包。', 'LibreOffice is processing the batch. Toolkit will then package the PDFs.'),
        steps: pdfSteps, step: 1,
      }
    case 'zip':
      return {
        ...running, title: t('正在打包 · ', 'Packaging · ') + nth,
        detail: file + t(' · 将转换成功的 PDF 加入压缩包', ' · Adding converted PDF to ZIP'),
        steps: pdfSteps, step: 2,
      }
    case 'convert':
      return {
        ...running,
        title: t('正在转换 · ', 'Converting · ') + nth,
        detail: file + ' · ' + (/\.(docx|pptx|xlsx)$/i.test(file)
          ? t('Office 文档使用 Flash 模式', 'Converting Office files in Flash mode')
          : t('正在提取文档内容', 'Extracting document contents')),
      }
    case 'finish':
      return { ...running, title: t('正在汇总本批结果', 'Collecting batch results') }
    default:
      return { ...running, title: t('等待开始转换', 'Waiting to convert'), detail: job.message }
  }
}
