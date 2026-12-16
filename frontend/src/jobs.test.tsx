import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'bun:test'
import type { ReactNode } from 'react'
import { JobsProvider } from './JobsProvider'
import { JobsContext, useToolJob, type AnyJob, type JobsContextValue } from './jobs'

const TOOL = '/tools/cache-purge'

// track() never resolves: the job has started but no frame has arrived.
function harness(overrides: Partial<JobsContextValue> = {}) {
  const value: JobsContextValue = {
    jobs: {},
    track: vi.fn((): Promise<AnyJob | null> => new Promise(() => {})),
    dismiss: vi.fn(),
    ...overrides,
  }
  const wrapper = ({ children }: { children: ReactNode }) => (
    <JobsContext.Provider value={value}>{children}</JobsContext.Provider>
  )
  return wrapper
}

describe('useToolJob', () => {
  it('keeps an interrupted write visible instead of reverting to a successful dry run', async () => {
    const tool = 'photos-library-filter'
    const progress = { phase: 'copy', current: 1, total: 2 }
    const job = { tool, items: [], message: '', error: null, created_at: '2026-08-10T11:00:00Z' }
    let stream: Stream
    class Stream extends EventTarget {
      constructor() { super(); stream = this }
      onerror!: () => void
      close() {}
    }
    const publish = (type: string, data: unknown) =>
      stream.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data) }))
    const previous = globalThis.EventSource
    Object.assign(globalThis, { EventSource: Stream })
    const poll = vi.spyOn(window as Window, 'fetch').mockImplementation(async () => new Response(null, { status: 404 }))
    const { result, unmount } = renderHook(() => useToolJob('/tools/' + tool), { wrapper: JobsProvider })
    const start = (job_id: string) => act(async () => { await result.current.start(async () => ({ job_id })) })
    try {
      for (const id of ['before-progress', 'copy', 'evicted']) {
        const preview = { ...job, id: 'dry-' + id, state: 'done', result: { dry_run: true } }
        await start(preview.id)
        await act(async () => { publish('done', preview) })
        expect(result.current.snapshot?.state).toBe('done')
        await start(id)
        expect(result.current.snapshot?.id).toBe(id)
        await act(async () => {
          if (id !== 'before-progress') {
            publish('progress', { ...job, id, state: 'running', result: null, progress, created_at: '2026-08-10T12:00:00Z' })
          }
          if (id === 'evicted') publish('done', { state: 'failed', items: [], message: '', error: 'This job is no longer available.' })
          else stream.onerror()
        })
        expect(result.current.snapshot).toMatchObject({ id, state: 'failed', sync: 'lost', result: null })
        if (id !== 'before-progress') expect(result.current.snapshot?.progress).toEqual(progress)
      }
    } finally {
      unmount()
      globalThis.EventSource = previous
      poll.mockRestore()
      sessionStorage.clear()
    }
  })

  it('reports running from the click, not from the first progress frame', async () => {
    const wrapper = harness()
    let release: (value: { job_id: string }) => void = () => {}
    const startFn = vi.fn(() => new Promise<{ job_id: string }>((r) => (release = r)))

    const { result } = renderHook(() => useToolJob(TOOL), { wrapper })
    expect(result.current.running).toBe(false)

    act(() => void result.current.start(startFn))
    await waitFor(() => expect(result.current.running).toBe(true))

    await act(async () => release({ job_id: 'j1' }))
    expect(result.current.running).toBe(true)
  })

  it('picks the newest job by creation time, not by map order', () => {
    const snap = (id: string, state: 'running' | 'done', created: string) => ({
      id,
      tool: 'remux',
      state,
      message: '',
      items: [],
      result: null,
      error: null,
      created_at: created,
    })
    const wrapper = harness({
      jobs: {
        // Newer-but-running first, older-but-done second: map order lies.
        b: { toolPath: TOOL, snapshot: snap('b', 'running', '2026-08-10T12:00:00Z') },
        a: { toolPath: TOOL, snapshot: snap('a', 'done', '2026-08-10T11:00:00Z') },
      },
    })
    const { result } = renderHook(() => useToolJob(TOOL), { wrapper })
    expect(result.current.snapshot?.id).toBe('b')
    expect(result.current.running).toBe(true)
  })
})
