// Jobs context and hooks. The provider is a separate module so Fast Refresh can hot-swap it.

import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react'
import { useToolBusy } from './toolHost'
import type { Job, JobStarted } from './types/api'
import type { Translate } from './i18n'

export type TrackedSnapshot<R> = Job<R> & { sync?: 'loading' | 'reconnecting' | 'lost' }
export type AnyJob = TrackedSnapshot<unknown>

export function syncMessage(job: AnyJob, t: Translate) {
  if (job.sync === 'loading') return t('正在获取任务进度', 'Getting task progress…')
  if (job.sync === 'reconnecting') return t('连接中断，正在重新获取进度', 'Connection lost. Reconnecting…')
  if (job.sync === 'lost') return t('无法确认任务结果', 'Task outcome unknown')
}

export interface TrackedJob {
  snapshot: AnyJob
  toolPath: string
}

// Preserve access to a running job if several IDs reattach out of order.
export function currentJobs(jobs: Record<string, TrackedJob>) {
  const latest = new Map<string, AnyJob>()
  for (const { toolPath, snapshot } of Object.values(jobs)) {
    const prev = latest.get(toolPath)
    const live = snapshot.state === 'running'
    if (!prev || (live !== (prev.state === 'running') ? live : snapshot.created_at > prev.created_at)) {
      latest.set(toolPath, snapshot)
    }
  }
  return latest
}

export interface JobsContextValue {
  jobs: Record<string, TrackedJob>
  track: (jobId: string, toolPath: string) => Promise<AnyJob | null>
  dismiss: (jobId: string) => void
}

export const JobsContext = createContext<JobsContextValue | null>(null)

export function useJobs(): JobsContextValue {
  const ctx = useContext(JobsContext)
  if (!ctx) throw new Error('useJobs must be used inside a <JobsProvider>')
  return ctx
}

interface ToolJob<R> {
  newTask: () => void
  start: (startFn: () => Promise<JobStarted>) => Promise<string | null>
  snapshot: TrackedSnapshot<R> | null
  running: boolean
  error: string | null
  setError: (message: string | null) => void
}

export function useToolJob<R>(toolPath: string): ToolJob<R> {
  const { jobs, track, dismiss } = useJobs()
  const inFlight = useRef(false)
  const snapshot = useMemo(() => (currentJobs(jobs).get(toolPath) ?? null) as TrackedSnapshot<R> | null, [jobs, toolPath])
  const [error, setError] = useState<string | null>(null)
  // Gate Start from the click, including while the server allocates an ID.
  const [starting, setStarting] = useState(false)

  const clearFinished = useCallback(() => {
    for (const [id, job] of Object.entries(jobs)) {
      if (job.toolPath === toolPath && job.snapshot.state !== 'running') dismiss(id)
    }
  }, [jobs, toolPath, dismiss])

  const start = useCallback(
    async (startFn: () => Promise<JobStarted>): Promise<string | null> => {
      if (inFlight.current || snapshot?.state === 'running') return null
      inFlight.current = true
      setError(null)
      setStarting(true)
      let id: string
      try {
        id = (await startFn()).job_id
      } catch (err) {
        inFlight.current = false
        setError((err as Error).message)
        setStarting(false)
        return null
      }
      // An accepted write supersedes its preview even if no progress frame ever arrives.
      clearFinished()
      track(id, toolPath)
        .catch((err: Error) => setError(err.message))
        .finally(() => {
          inFlight.current = false
          setStarting(false)
        })
      return id
    },
    [track, toolPath, snapshot?.state, clearFinished],
  )

  const running = starting || (snapshot ? snapshot.state === 'running' : false)
  useToolBusy(running)
  const newTask = () => {
    if (running || inFlight.current) return
    clearFinished()
    setError(null)
  }
  return { start, snapshot, running, error, setError, newTask }
}
