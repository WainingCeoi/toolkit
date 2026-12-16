import { useState, type ReactNode } from 'react'
import { api } from '../api'
import type { AnyJob } from '../jobs'
import Button from './Button'
import Icon from './Icon'
import ProgressPanel, { type ProgressPanelProps } from './ProgressPanel'

interface JobPanelProps extends Partial<ProgressPanelProps> {
  snapshot: AnyJob | null
  stopHint?: string
  children?: ReactNode
}

export default function JobPanel({ snapshot, stopHint, children, actions, ...panel }: JobPanelProps) {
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
      setFailure({ id, message: (err as Error).message || '停止失败，请重试。' })
    }
  }

  const stop = live && !stopping && (
    <Button size="sm" onClick={() => setConfirm(id)}><Icon name="stop" size={14} />{snapshot.items.length ? '停止本批' : '停止任务'}</Button>
  )
  const labels = { running: '正在处理', done: '已完成', failed: '处理失败', cancelled: '已停止' }
  return (
    <div className="job-report">
      <ProgressPanel
        {...panel}
        status={panel.status ?? state}
        title={snapshot.syncMessage ?? (stopping ? '正在停止…' : panel.title ?? labels[state])}
        detail={stopping ? '停止请求已发送，正在等待任务结束。' : panel.detail ?? error}
        startedAt={snapshot.created_at}
        finishedAt={snapshot.finished_at}
        actions={stop || actions ? <>{actions}{stop}</> : undefined}
      />
      {live && !stopping && confirm === id && (
        <div className="note warn" role="alert" onKeyDown={e => { if (e.key === 'Escape') setConfirm('') }}>
          <strong>停止本次任务？</strong>
          <p>{stopHint ?? '已完成的操作将保留。再次处理需要重新开始。'}</p>
          <div className="row">
            <Button variant="danger" size="sm" onClick={cancel}>确认停止</Button>
            <Button size="sm" onClick={() => setConfirm('')}>继续处理</Button>
          </div>
        </div>
      )}
      {live && failure?.id === id && <div className="note error" role="alert">{failure.message}</div>}
      {state === 'failed' && error && panel.detail && panel.detail !== error && <div className="note error">{error}</div>}
      {children}
    </div>
  )
}
