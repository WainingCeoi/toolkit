import { useEffect, useState, type ReactNode } from 'react'
import { useToolActive } from '../toolHost'
import { useI18n } from '../i18n'
import Icon from './Icon'

export type ProgressStatus = 'running' | 'waiting' | 'done' | 'failed' | 'partial' | 'cancelled'

export interface ProgressPanelProps {
  title: string
  status: ProgressStatus
  detail?: ReactNode
  steps?: readonly string[]
  step?: number
  actions?: ReactNode
  segments?: ReactNode
  progress?: { current: number; total: number }
  startedAt?: string | null
  finishedAt?: string | null
}

export function StatusIcon({ status }: { status: ProgressStatus }) {
  const icon = { waiting: 'clock', done: 'success', failed: 'error', partial: 'warning', cancelled: 'stopped' } as const
  return status === 'running'
    ? <span className="btn-spinner status-running" aria-hidden="true" />
    : <Icon name={icon[status]} className={'status-' + status} size={17} />
}

export function Elapsed({ start, end }: { start?: string | null; end?: string | null }) {
  const { t } = useI18n()
  const visible = useToolActive()
  const [fallback] = useState(() => Date.now())
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!visible || end) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [visible, end])
  const seconds = Math.max(0, Math.floor(((end ? Date.parse(end) : now) - (start ? Date.parse(start) : fallback)) / 1000))
  if (!Number.isFinite(seconds)) return null
  const pad = (n: number) => String(n).padStart(2, '0')
  const duration = end && seconds === 0 ? t('不到 1 秒', '< 1 s') : `${pad(Math.floor(seconds / 60))}:${pad(seconds % 60)}`
  return <span className="elapsed"><Icon name="clock" size={14} />{end ? t('耗时', 'Duration') : t('已用', 'Elapsed')} {duration}</span>
}

export function Meter({ current, total, label }: { current: number; total: number; label: string }) {
  if (total <= 0) return null
  const n = Math.min(total, Math.max(0, current))
  return (
    <span className="meter" role="progressbar" aria-label={label} aria-valuenow={n} aria-valuemin={0} aria-valuemax={total}>
      <span style={{ width: (n / total) * 100 + '%' }} />
    </span>
  )
}

export default function ProgressPanel({
  status, title, detail, steps, step, actions, segments, progress, startedAt, finishedAt,
}: ProgressPanelProps) {
  const { t } = useI18n()
  const live = status === 'running'
  const parts = title.split(/(\d+\s*\/\s*\d+)/)
  return (
    <section className={'progress-panel is-' + status}>
      <div className="progress-top">
        <div className="progress-title">
          <StatusIcon status={status} />
          <h2 role="status">{parts.map((part, i) => i % 2 ? <strong key={i}>{part}</strong> : part)}</h2>
          {(live || (startedAt && finishedAt)) && <Elapsed start={startedAt} end={finishedAt} />}
        </div>
        {actions && <div className="row">{actions}</div>}
      </div>
      {segments}
      {progress && live && <Meter label={title} {...progress} />}
      {detail && <div className="progress-detail">{detail}</div>}
      {steps && step !== undefined && (
        <ol className="progress-steps" aria-label={t('处理阶段', 'Processing stages')}>
          {steps.map((text, index) => (
            <li key={text} aria-current={index === step ? 'step' : undefined}>
              {index < step ? <StatusIcon status="done" /> : <span>{index + 1}</span>}{text}
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
