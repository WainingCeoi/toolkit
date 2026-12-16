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
      result: null, error: null, created_at: '', sync: 'loading',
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
    let latest = pending(id, toolPath).snapshot
    const update = (snapshot: AnyJob) => {
      // Eviction mid-stream sends a short failure event without the job ID.
      if (snapshot.state === 'failed' && !snapshot.id) {
        snapshot = { ...latest, state: 'failed', sync: 'lost', error: snapshot.error }
      }
      latest = snapshot
      setJobs(prev => ({ ...prev, [id]: { toolPath, snapshot } }))
    }
    const disconnected = () => {
      setJobs(prev => {
        const job = prev[id]
        if (!job) return prev
        const snapshot = { ...job.snapshot, sync: 'reconnecting' as const }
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
      update(latest)
    }

    try {
      return await followJob<unknown>(id, update, disconnected)
    } catch (err) {
      const lost = err instanceof ApiError && err.status === 404
      const error = lost ? 'This job is no longer available.' : (err as Error).message
      update({ ...latest, sync: lost ? 'lost' : undefined, state: 'failed', error })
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
