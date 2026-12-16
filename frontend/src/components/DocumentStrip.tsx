import { documentState } from '../docProgress'
import type { Job } from '../types/api'
import './document-strip.css'

export default function DocumentStrip({ job }: { job: Job<unknown> }) {
  if (job.state !== 'running' || job.progress?.index == null) return null
  return (
    <span className="doc-strip" aria-label="本阶段文档顺序">
      {job.items.map(({ name }, i) => (
        <span key={name} data-status={documentState(job, i)} title={name} />
      ))}
    </span>
  )
}
