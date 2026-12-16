import { documentState } from '../docProgress'
import { useI18n } from '../i18n'
import type { Job } from '../types/api'
import './document-strip.css'

export default function DocumentStrip({ job }: { job: Job<unknown> }) {
  const { t } = useI18n()
  if (job.state !== 'running' || job.progress?.index == null) return null
  return (
    <span className="doc-strip" aria-label={t('本阶段文档顺序', 'Document order for this stage')}>
      {job.items.map(({ name }, i) => (
        <span key={name} data-status={documentState(job, i)} title={name} />
      ))}
    </span>
  )
}
