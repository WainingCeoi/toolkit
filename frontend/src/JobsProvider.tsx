import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { ApiError, api, followJob } from './api'
import { JobsContext, type AnyJob, type TrackedJob } from './jobs'
import { readSessionArray, writeSession } from './sessionStore'
import { parseToolSlug } from './tabs'
import { isToolSlug } from './pages'

const TRACKED_KEY = 'toolkit.trackedJobs'

function pending(id: string, toolPath: string): TrackedJob {
  return {
    toolPath,
    snapshot: {
      id, tool: parseToolSlug(toolPath) ?? '', state: 'running', items: [], message: '',
      result: null, error: null, created_at: '', syncMessage: '正在获取任务进度',
    },
  }
}

function restoreJobs(): Record<string, TrackedJob> {
  const jobs: Record<string, TrackedJob> = {}
  for (const entry of readSessionArray(TRACKED_KEY)) {
    if (!entry || typeof entry !== 'object') continue
    const { id, toolPath } = entry as Record<string, unknown>
    if (typeof id !== 'string' || !/^[\w-]+$/.test(id) || typeof toolPath !== 'string') continue
    if (!isToolSlug(parseToolSlug(toolPath) ?? '')) continue
    jobs[id] = pending(id, toolPath)
  }
  return jobs
}

export function JobsProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState(restoreJobs)
  const restored = useRef(jobs)
  const followed = useRef(new Set<string>())

  const dismiss = useCallback((jobId: string) => {
    followed.current.delete(jobId)
    setJobs(prev => {
      const next = { ...prev }
      delete next[jobId]
      return next
    })
  }, [])

  const track = useCallback(async (id: string, toolPath: string): Promise<AnyJob | null> => {
    if (followed.current.has(id)) return null
    followed.current.add(id)
    // Register the ID before the first SSE event, including when restoring the page.
    const initial = pending(id, toolPath)
    const update = (snapshot: AnyJob) => {
      setJobs(prev => ({
        ...prev,
        [id]: { toolPath, snapshot: { ...initial.snapshot, syncMessage: undefined, ...snapshot } },
      }))
    }
    const disconnected = () => {
      setJobs(prev => {
        const job = prev[id]
        if (!job) return prev
        const snapshot = { ...job.snapshot, syncMessage: '连接中断，正在重新获取进度' }
        return { ...prev, [id]: { toolPath, snapshot } }
      })
    }
    if (restored.current[id]) {
      try {
        const snapshot = await api.job(id)
        update(snapshot)
        if (snapshot.state !== 'running') return snapshot
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          dismiss(id)
          return null
        }
        disconnected()
      }
    } else {
      update(initial.snapshot)
    }

    try {
      return await followJob<unknown>(id, update, disconnected)
    } catch (err) {
      const error = err instanceof ApiError && err.status === 404
        ? '任务记录已过期，请核对输出后再开始新任务。' : (err as Error).message
      update({ ...initial.snapshot, syncMessage: undefined, state: 'failed', error })
      return null
    }
  }, [dismiss])

  useEffect(() => {
    for (const [id, { toolPath }] of Object.entries(restored.current)) void track(id, toolPath)
  }, [track])

  useEffect(() => {
    const entries = Object.entries(jobs).map(([id, { toolPath }]) => ({ id, toolPath }))
    writeSession(TRACKED_KEY, JSON.stringify(entries))
  }, [jobs])

  return <JobsContext.Provider value={{ jobs, track, dismiss }}>{children}</JobsContext.Provider>
}
