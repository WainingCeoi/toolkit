import type { ProgressStatus } from './components/ProgressPanel'
import type { DocConvertResult, Job, JobItemState } from './types/api'

const pdfSteps = ['清理修订和批注', '批量转换', '打包 PDF']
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

export function documentProgress(job: Job<DocConvertResult>): DocumentProgress {
  const { state, progress, items, result } = job
  const word = job.tool === 'doc-to-pdf'
  if (state === 'failed') return { status: state, title: '转换未完成' }
  if (state !== 'running') {
    const done = result?.done.length ?? 0
    const failed = result?.failed.length ?? 0
    const left = items.length - done - failed
    const summary = [
      done && `${done} 份成功`,
      failed && `${failed} 份失败`,
      left > 0 && `${left} 份未完成`,
    ].filter(Boolean).join('，')
    const stopped = state === 'cancelled'
    return {
      status: stopped ? state : failed ? (done ? 'partial' : 'failed') : 'done',
      title: stopped ? `已停止 · ${summary || '未开始转换'}` : summary || '转换已结束',
      detail: !result?.artifact_id
        ? '本批没有可下载的结果，原文件保持不变。'
        : word
          ? 'converted_pdfs.zip · 包含成功转换的 PDF'
          : 'markdown.zip · 包含 Markdown 文件和提取的图片等资源',
    }
  }

  const { phase, index, current, total } = progress ?? {}
  const file = index === undefined ? '' : items[index]?.name
  const nth = `第 ${current} / ${total} 份`
  const running = { status: 'running' } as const
  switch (phase) {
    case 'lock':
      return { ...running, title: '等待 LibreOffice', detail: '转换服务空闲后将自动开始。' }
    case 'clean':
      return { ...running, title: `正在清理 · ${nth}`, detail: `${file} · 接受修订并移除批注`, steps: pdfSteps, step: 0 }
    case 'batch':
      return { ...running, title: `正在批量转换 ${total} 份文档`, detail: 'LibreOffice 正在处理整批文档，完成后会自动打包。', steps: pdfSteps, step: 1 }
    case 'zip':
      return { ...running, title: `正在打包 · ${nth}`, detail: `${file} · 将转换成功的 PDF 加入压缩包`, steps: pdfSteps, step: 2 }
    case 'convert':
      return {
        ...running,
        title: `正在转换 · ${nth}`,
        detail: `${file} · ${/\.(docx|pptx|xlsx)$/i.test(file) ? 'Office 文档使用 Flash 模式' : '正在提取文档内容'}`,
      }
    case 'finish':
      return { ...running, title: '正在汇总本批结果' }
    default:
      return { ...running, title: '等待开始转换', detail: job.message }
  }
}
