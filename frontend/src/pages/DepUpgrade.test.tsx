import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'bun:test'
import { JobsContext } from '../jobs'
import type { Job, DepScanResult } from '../types/api'
import DepUpgrade from './DepUpgrade'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('requires an explicit choice and sends only the checked projects with updates', async () => {
  const targets = ['alpha', 'beta', 'current'].map(name => ({
    project: { name, root: '/projects/' + name },
    rel: name + '/.python-version', kind: 'python', error: null,
    bumps: name === 'current' ? [] : [{ name: 'Python', table: 'python', old: '3.13.1', new: '3.13.2', major: false }],
  }))
  const snapshot: Job<DepScanResult> = {
    id: 'scan', tool: 'dep-upgrade', state: 'done', items: [], error: null, message: '', created_at: '',
    result: { root: '/projects', targets, total_bumps: 2 },
  }
  const jobs = { scan: { toolPath: '/tools/dep-upgrade', snapshot } }
  const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    Response.json({ written_total: 1, results: [], commits: [] }),
  )
  render(
    <JobsContext.Provider value={{ jobs, track: async () => null, dismiss: vi.fn() }}>
      <DepUpgrade />
    </JobsContext.Provider>,
  )

  const apply = screen.getByRole('button', { name: '应用更新并提交' }) as HTMLButtonElement
  expect(apply.disabled).toBe(true)
  const all = screen.getByLabelText('全选可升级项目') as HTMLInputElement
  fireEvent.click(all)
  expect(apply.textContent).toBe('应用 2 项更新并提交')
  fireEvent.click(screen.getByLabelText('选择 alpha'))
  expect(all.indeterminate).toBe(true)
  expect(apply.textContent).toBe('应用 1 项更新并提交')
  fireEvent.click(apply)
  await screen.findByText('已应用 1 项更新')
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toMatchObject({
    scan_job_id: 'scan', project_roots: ['/projects/beta'],
  })
})
