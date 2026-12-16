import { useState, type ReactNode } from 'react'
import { counted, useI18n, type Translate } from '../i18n'
import { artifactUrl } from '../api'
import Button from '../components/Button'
import CodeBox from '../components/CodeBox'
import DocumentStrip from '../components/DocumentStrip'
import FileDrop from '../components/FileDrop'
import Icon from '../components/Icon'
import JobPanel from '../components/JobPanel'
import ProgressPanel from '../components/ProgressPanel'
import ToolHeader from '../components/ToolHeader'
import ToolIcon from '../components/ToolIcon'
import { documentProgress, documentState } from '../docProgress'
import { useToolJob } from '../jobs'
import type { DocConvertResult, Job, JobStarted } from '../types/api'
import './documents.css'

type DocumentJob = Job<DocConvertResult>
type DocumentSlug = 'doc-to-pdf' | 'doc-to-markdown'

function errorSummary(error: string, t: Translate) {
  if (/file is not a zip file/i.test(error)) return t('文档为空或格式无效，请检查原件。', 'The document is empty or invalid. Check the original file.')
  if (/libreoffice timed out/i.test(error)) return t('LibreOffice 转换超时，请尝试分批处理。', 'LibreOffice timed out. Try a smaller batch.')
  if (/no PDF produced/i.test(error)) return t('没有生成 PDF，请检查原件是否能正常打开。', 'No PDF was created. Check that the original file opens.')
  return null
}

function DocumentList({ job, slug }: { job: DocumentJob; slug: DocumentSlug }) {
  const { t, errorText } = useI18n()
  const rows = job.items.map((item, i) => ({ ...item, status: documentState(job, i) }))
  const phase = job.progress?.phase
  const statuses = {
    running: phase === 'clean' ? t('清理中', 'Cleaning') : phase === 'zip' ? t('打包中', 'Packaging') : t('转换中', 'Converting'),
    batch: t('整批转换', 'Batch conversion'),
    passed: t('已处理', 'Processed'),
    pending: t('等待中', 'Waiting'),
    done: t('成功', 'Succeeded'),
    failed: t('失败', 'Failed'),
    unfinished: t('未完成', 'Unfinished'),
  }
  type Status = keyof typeof statuses
  const [filter, setFilter] = useState<Status | 'all'>('all')
  const filters = (Object.keys(statuses) as Status[])
    .map(status => ({ status, count: rows.filter(r => r.status === status).length }))
    .filter(f => f.count > 0 && f.count < rows.length)
  const selected = filters.some(f => f.status === filter) ? filter : 'all'
  return (
    <section aria-label={t('本批文档', 'Batch documents')}>
      <div className="status-tabs">
        <button type="button" aria-pressed={selected === 'all'} onClick={() => setFilter('all')}>
          {phase === 'batch' ? t('整批文档', 'All documents') : t('全部', 'All')} <small>{rows.length}</small>
        </button>
        {filters.map(({ status, count }) => (
          <button type="button" key={status} aria-pressed={selected === status} onClick={() => setFilter(status)}>
            {statuses[status]} <small>{count}</small>
          </button>
        ))}
      </div>
      {rows.filter(row => selected === 'all' || row.status === selected).map(({ name, status, error }) => (
        <div className="doc-line" data-status={status} key={name}>
          <ToolIcon slug={slug} size={32} />
          <span className="grow">{name}</span>
          {status === 'passed' && <small>{t('结果待汇总', 'Awaiting results')}</small>}
          {error && <span className="doc-error">{errorSummary(error, t) ?? errorText(error.split('\n')[0])}</span>}
          <span className="doc-state">
            {status === 'done' && <Icon name="check" size={15} />}
            {status === 'pending' && <Icon name="clock" size={15} />}
            {status === 'failed' && <Icon name="close" size={15} />}
            {statuses[status]}
          </span>
        </div>
      ))}
    </section>
  )
}

function BatchReport({ job, slug, newTask }: { job: DocumentJob; slug: DocumentSlug; newTask: () => void }) {
  const { t } = useI18n()
  const live = job.state === 'running'
  const result = job.result
  return (
    <JobPanel
      snapshot={job}
      {...documentProgress(job, t)}
      stopHint={t('将停止本批转换。结束后可下载已打包的成功项。', 'This will stop the batch. You can download any files already packaged in the ZIP.')}
      segments={<DocumentStrip job={job} />}
      actions={!live && <Button size="sm" onClick={newTask}>{t('新建任务', 'New task')}</Button>}
    >
      {live && slug === 'doc-to-markdown' && (
        <p className="hint">
          {t('首次运行可能需要下载模型。转换结束后会逐份显示结果。',
            'The first run may download models. Each document will have its own result once conversion finishes.')}
        </p>
      )}
      {!live && result?.artifact_id && (
        <Button as="a" variant="primary" href={artifactUrl(result.artifact_id)}>
          <Icon name="download" size={16} /> {t(`下载 ${result.done.length} 份结果（ZIP）`, `Download ${counted(result.done.length, 'file')} (ZIP)`)}
        </Button>
      )}
      {job.items.length > 0 && (
        <DocumentList key={job.id} job={job} slug={slug} />
      )}
      {result && result.failed.length > 0 && (
        <details className="expander">
          <summary>{t(`查看和复制失败记录（${result.failed.length}）`, `View and copy errors (${result.failed.length})`)}</summary>
          <div className="body">
            <CodeBox text={result.failed.map(([name, reason]) => `${name}: ${reason}`).join('\n')} />
          </div>
        </details>
      )}
    </JobPanel>
  )
}

interface BatchProps {
  slug: DocumentSlug
  accept: string
  convert: (form: FormData) => Promise<JobStarted>
  unavailable?: boolean
  children: ReactNode
}

export default function DocumentBatch({ slug, accept, convert, unavailable, children }: BatchProps) {
  const { t, errorText } = useI18n()
  const [files, setFiles] = useState<File[]>([])
  const [excluded, setExcluded] = useState(new Set<File>())
  const { start, snapshot, running, error, newTask } = useToolJob<DocConvertResult>(`/tools/${slug}`)
  const selected = files.filter(file => !excluded.has(file))
  const extensions = accept.split(',')
  const unsupported = selected.find(file => !extensions.some(ext => file.name.toLowerCase().endsWith(ext)))

  function choose(next: File[]) {
    setFiles(next)
    setExcluded(new Set(next.filter(file => excluded.has(file))))
  }

  function toggle(file: File) {
    const next = new Set(excluded)
    if (next.has(file)) next.delete(file)
    else next.add(file)
    setExcluded(next)
  }

  async function submit() {
    const form = new FormData()
    selected.forEach(file => form.append('files', file))
    if (await start(() => convert(form))) choose([])
  }

  return (
    <div className="documents">
      <ToolHeader slug={slug} />
      {error && <div className="note error" role="alert">{errorText(error)}</div>}
      {running && snapshot?.state !== 'running' ? (
        <ProgressPanel
          status="running" title={t('正在提交文档', 'Uploading documents')}
          detail={t('上传完成后会自动开始转换。', 'Conversion starts automatically after the upload.')}
        />
      ) : snapshot ? (
        <BatchReport job={snapshot} slug={slug} newTask={newTask} />
      ) : (
        <>
          <div className="row">
            <h2 className="grow">{t('选择文档', 'Choose documents')}</h2>
            {files.length > 0 && (
              <>
                <small>{t(`已选 ${selected.length} / ${files.length}`, `${selected.length} / ${files.length} selected`)}</small>
                <Button size="sm" variant="ghost" onClick={() => setExcluded(new Set(excluded.size ? [] : files))}>
                  {excluded.size ? t('全选', 'Select all') : t('取消全选', 'Deselect all')}
                </Button>
              </>
            )}
          </div>
          <FileDrop
            accept={accept}
            files={files}
            onChange={choose}
            hint={slug === 'doc-to-pdf'
              ? t('拖放或点击添加 Word 文档', 'Drop Word documents here or click to browse')
              : t('拖放或点击添加文档和图片', 'Drop documents and images here or click to browse')}
            renderFile={(file, size) => (
              <label className="doc-choice">
                <input type="checkbox" checked={!excluded.has(file)} onChange={() => toggle(file)} />
                <ToolIcon slug={slug} size={28} />
                <span className="grow">{file.name}</span>
                <small>{size}</small>
              </label>
            )}
          />
          {unsupported && (
            <div className="note warn" role="alert">
              {t(`不支持「${unsupported.name}」，请取消勾选或移除。`, `Unsupported file “${unsupported.name}”. Deselect or remove it.`)}
            </div>
          )}
          {children}
          <Button variant="primary" disabled={!selected.length || !!unsupported || unavailable} onClick={submit}>
            {selected.length
              ? t(`开始转换 ${selected.length} 份文档`, `Convert ${counted(selected.length, 'document')}`)
              : t('开始转换', 'Start conversion')}
          </Button>
        </>
      )}
    </div>
  )
}
