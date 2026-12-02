import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Layout from './Layout'
import { JobsContext, type JobsContextValue } from './jobs'
import { useToolBusy } from './toolHost'

vi.mock('./pages', () => ({
  PAGES: {
    'web-images-to-pdf': function CapturePage() {
      const [url, setUrl] = useState('')
      const [busy, setBusy] = useState(false)
      useToolBusy(busy)
      return (
        <div>
          <label>Page URL<input value={url} onChange={e => setUrl(e.target.value)} /></label>
          <button onClick={() => setBusy(!busy)}>{busy ? 'Finish capture' : 'Begin capture'}</button>
        </div>
      )
    },
    'cache-purge': function CleanupPage() { return <h1>Cleanup test</h1> },
  },
  isToolSlug: (slug: string) => ['web-images-to-pdf', 'cache-purge'].includes(slug),
}))

const manifest = [{ name: 'Files & Tools', tools: [
  { slug: 'web-images-to-pdf', title: '🌐 Web Images to PDF', description: 'Capture images from a web page.' },
  { slug: 'cache-purge', title: '🧹 Cache Purge', description: 'Find and remove junk files.' },
] }]

beforeEach(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn() })
  sessionStorage.clear()
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })))
  Element.prototype.scrollIntoView = vi.fn()
  vi.stubGlobal('fetch', vi.fn((url: string) => Promise.resolve(new Response(JSON.stringify(
    url.endsWith('/health') ? { ok: true, ffmpeg: true, soffice: true, mineru: true } : manifest,
  ), { headers: { 'Content-Type': 'application/json' } }))))
})

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function mount() {
  const value: JobsContextValue = { jobs: {}, track: async () => null, dismiss: vi.fn() }
  const router = createMemoryRouter([{ path: '*', element: <Layout /> }], { initialEntries: ['/tools/web-images-to-pdf'] })
  render(<JobsContext.Provider value={value}><RouterProvider router={router} /></JobsContext.Provider>)
  return router
}

describe('workspace navigation', () => {
  it('preserves tool input when switching tabs and chooses a neighbour after close', async () => {
    const router = mount()
    await screen.findByRole('link', { name: 'Cache Purge' })
    const url = 'https://example.test/page'
    fireEvent.change(screen.getByLabelText('Page URL'), { target: { value: url } })
    fireEvent.click(screen.getByRole('link', { name: 'Cache Purge' }))
    await screen.findByRole('heading', { name: 'Cleanup test' })
    fireEvent.click(screen.getByRole('navigation', { name: 'Open tools' }).querySelector('a')!)
    expect((screen.getByLabelText('Page URL') as HTMLInputElement).value).toBe(url)
    fireEvent.click(screen.getByRole('button', { name: 'Close Web Images to PDF' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/tools/cache-purge'))
    expect(screen.queryByLabelText('Page URL')).toBeNull()
  })

  it('holds a tab open while a capture is busy', async () => {
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Begin capture' }))
    expect((screen.getByRole('button', { name: 'Close Web Images to PDF' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Finish capture' }))
    expect((screen.getByRole('button', { name: 'Close Web Images to PDF' }) as HTMLButtonElement).disabled).toBe(false)
  })
})
