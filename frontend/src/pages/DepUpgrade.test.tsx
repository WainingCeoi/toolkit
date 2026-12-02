import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { JobsContext } from '../jobs'
import type { DepScanResult, Job } from '../types/api'
import DepUpgrade from './DepUpgrade'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('requires a new scan when dismissing a failed job restores a different folder', async () => {
  const toolPath = '/tools/dep-upgrade'
  const job = { tool: 'dep-upgrade', created_at: '', message: '', items: [] }
  const done = (id: string, root: string): Job<DepScanResult> => ({
    ...job, id, state: 'done', error: null,
    result: { root, total_bumps: 1, targets: [{
      rel: 'package.json', kind: 'npm', error: null,
      bumps: [{ name: id, table: 'dependencies', old: '1.0.0', new: '1.1.0', major: false }],
    }] },
  })
  const track = vi.fn(async () => null)
  function page(...snapshots: Job<DepScanResult>[]) {
    const jobs = Object.fromEntries(snapshots.map(snapshot => [snapshot.id, { toolPath, snapshot }]))
    return <JobsContext.Provider value={{ jobs, track, dismiss: vi.fn() }}><DepUpgrade /></JobsContext.Provider>
  }
  const scan = () => act(async () => { fireEvent.click(screen.getByRole('button', { name: /Scan for updates/ })) })
  const apply = () => screen.queryByRole<HTMLButtonElement>('button', { name: /Apply 1 upgrade/ })
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(Response.json({ job_id: 'failed-b' }))
    .mockResolvedValueOnce(Response.json({ job_id: 'retry-b' })))

  const a = done('package-from-a', '/home/test/A')
  const view = render(page(a))
  const input = screen.getByLabelText<HTMLInputElement>('Project folder')
  expect(input.value).toBe('/home/test/A')
  expect(apply()?.disabled).toBe(false)

  fireEvent.change(input, { target: { value: '~/B' } })
  await scan()
  expect(track).toHaveBeenCalledWith('failed-b', toolPath)
  view.rerender(page(a, { ...job, id: 'failed-b', state: 'failed', result: null, error: 'B failed' }))
  expect(screen.getByText('B failed')).toBeTruthy()
  view.rerender(page(a))
  expect(input.value).toBe('~/B')
  expect(apply()).toBeNull()
  expect(screen.queryByText('package-from-a')).toBeNull()
  expect(screen.getByText(/re-scan before applying/i)).toBeTruthy()

  await scan()
  view.rerender(page(a, done('retry-b', '/home/test/B')))
  expect(input.value).toBe('~/B')
  expect(apply()?.disabled).toBe(false)
})
