import { useState, type ReactNode } from 'react'
import { api } from '../api'
import { syncMessage, type AnyJob } from '../jobs'
import { useI18n } from '../i18n'
import Button from './Button'
import Icon from './Icon'
import ProgressPanel, { type ProgressPanelProps } from './ProgressPanel'

interface JobPanelProps extends Partial<ProgressPanelProps> {
  snapshot: AnyJob | null
  stopHint?: string
  children?: ReactNode
}

export default function JobPanel({ snapshot, stopHint, children, actions, ...panel }: JobPanelProps) {
  const { t, errorText } = useI18n()
  const [confirm, setConfirm] = useState('')
  const [requested, setRequested] = useState('')
  const [failure, setFailure] = useState<{ id: string; message: string } | null>(null)
  if (!snapshot) return null
  const { id, state, error } = snapshot
  const live = state === 'running'
  const stopping = live && (snapshot.cancelling || requested === id)
  const cancel = async () => {
    setRequested(id)
    setFailure(null)
    setConfirm('')
    try {
      await api.cancelJob(id)
    } catch (err) {
      setRequested('')
      setFailure({ id, message: (err as Error).message })
    }
  }

  const stop = live && !stopping && (
    <Button size="sm" onClick={() => setConfirm(id)}><Icon name="stop" size={14} />{snapshot.items.length ? t('停止本批', 'Stop batch') : t('停止任务', 'Stop task')}</Button>
  )
  const labels = {
    running: t('正在处理', 'Processing'), done: t('已完成', 'Completed'),
    failed: t('处理失败', 'Failed'), cancelled: t('已停止', 'Stopped'),
  }
  const detail = panel.detail && panel.detail !== error ? panel.detail : error && errorText(error)
  return (
    <div className="job-report">
      <ProgressPanel
        {...panel}
        status={panel.status ?? state}
        title={syncMessage(snapshot, t) ?? (stopping ? t('正在停止…', 'Stopping…') : panel.title ?? labels[state])}
        detail={stopping ? t('停止请求已发送，正在等待任务结束。', 'Stop requested. Waiting for the task to finish.') : detail}
        startedAt={snapshot.created_at}
        finishedAt={snapshot.finished_at}
        actions={stop || actions ? <>{actions}{stop}</> : undefined}
      />
      {live && !stopping && confirm === id && (
        <div className="note warn" role="alert" onKeyDown={e => { if (e.key === 'Escape') setConfirm('') }}>
          <strong>{t('停止本次任务？', 'Stop this task?')}</strong>
          <p>{stopHint ?? t('已完成的操作将保留。再次处理需要重新开始。', 'Completed work will be kept. You will need to start a new task to run again.')}</p>
          <div className="row">
            <Button variant="danger" size="sm" onClick={cancel}>{t('确认停止', 'Confirm stop')}</Button>
            <Button size="sm" onClick={() => setConfirm('')}>{t('继续处理', 'Keep running')}</Button>
          </div>
        </div>
      )}
      {live && failure?.id === id && <div className="note error" role="alert">{failure.message ? errorText(failure.message) : t('停止失败，请重试。', 'Could not stop the task. Try again.')}</div>}
      {state === 'failed' && error && panel.detail && panel.detail !== error && <div className="note error">{errorText(error)}</div>}
      {children}
    </div>
  )
}
