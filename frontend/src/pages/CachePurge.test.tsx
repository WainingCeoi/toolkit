import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { JobsContext } from '../jobs'
import CachePurge from './CachePurge'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('invalidates the delete preview when patterns change', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    scan_id: 'scan1', files: ['/tmp/a.log'], errors: [], total_bytes: 4, rejected_tokens: [],
  }), { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <JobsContext.Provider value={{ jobs: {}, track: async () => null, dismiss: () => {} }}>
      <CachePurge />
    </JobsContext.Provider>,
  )
  fireEvent.click(screen.getByRole('button', { name: /扫描缓存/ }))
  await screen.findByText('a.log')
  fireEvent.click(screen.getByRole('checkbox'))

  const patterns = screen.getByLabelText('扩展名或匹配规则') as HTMLInputElement
  const original = patterns.value
  fireEvent.change(patterns, { target: { value: '*.tmp' } })
  expect(screen.queryByRole('button', { name: /永久删除 1 个文件/ })).toBeNull()
  expect(screen.queryByText('a.log')).toBeNull()
  expect(screen.getByText('目录或规则已更改，请重新扫描。')).toBeTruthy()

  fireEvent.change(patterns, { target: { value: original } })
  expect((screen.getByRole('button', { name: /永久删除 1 个文件/ }) as HTMLButtonElement).disabled).toBe(true)
  expect(fetchMock).toHaveBeenCalledTimes(1)
})
