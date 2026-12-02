import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { JobsContext } from '../jobs'
import CachePurge from './CachePurge'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('invalidates the confirmed deletion when the server rejects its preview', async () => {
  const response = (body: unknown, code = 200) => new Response(JSON.stringify(body), {
    status: code,
    headers: { 'Content-Type': 'application/json' },
  })
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response({
      scan_id: 'scan1', files: ['/tmp/a.log'], errors: [], total_bytes: 4, rejected_tokens: [],
    }))
    .mockResolvedValueOnce(response({ detail: 'Cannot start this job' }, 409))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <JobsContext.Provider value={{ jobs: {}, track: async () => null, dismiss: () => {} }}>
      <CachePurge />
    </JobsContext.Provider>,
  )
  fireEvent.click(screen.getByRole('button', { name: /Scan folder/ }))
  await screen.findByText('a.log')
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByRole('button', { name: /Delete 1 file/ }))
  await screen.findByText('Cannot start this job')

  const [url, options] = fetchMock.mock.calls[1]
  expect(url).toBe('/api/purge/delete')
  expect(options.method).toBe('POST')
  expect(JSON.parse(options.body)).toEqual({ scan_id: 'scan1' })
  expect(screen.queryByRole('button', { name: /Delete 1 file/ })).toBeNull()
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
  fireEvent.click(screen.getByRole('button', { name: /Scan folder/ }))
  await screen.findByText('a.log')
  fireEvent.click(screen.getByRole('checkbox'))

  const patterns = screen.getByLabelText('Cache extensions / patterns') as HTMLInputElement
  const original = patterns.value
  fireEvent.change(patterns, { target: { value: '*.tmp' } })
  expect(screen.queryByRole('button', { name: /Delete 1 file/ })).toBeNull()
  expect(screen.queryByText('a.log')).toBeNull()
  expect(screen.getByText('Preview needs a refresh')).toBeTruthy()

  fireEvent.change(patterns, { target: { value: original } })
  expect((screen.getByRole('button', { name: /Delete 1 file/ }) as HTMLButtonElement).disabled).toBe(true)
  expect(fetchMock).toHaveBeenCalledTimes(1)
})
