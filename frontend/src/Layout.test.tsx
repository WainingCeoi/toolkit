import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Layout from './Layout'
import LanguageProvider from './LanguageProvider'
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

let locale: string
beforeEach(() => {
  locale = 'zh-CN'
  vi.spyOn(navigator, 'language', 'get').mockImplementation(() => locale)
  localStorage.clear()
  sessionStorage.clear()
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })))
  Element.prototype.scrollIntoView = vi.fn()
  vi.stubGlobal('fetch', vi.fn((url: string) => Promise.resolve(new Response(JSON.stringify(
    url.endsWith('/health') ? { ok: true, ffmpeg: true, soffice: true } : manifest,
  ), { headers: { 'Content-Type': 'application/json' } }))))
})

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

function mount() {
  const value: JobsContextValue = { jobs: {}, track: async () => null, dismiss: vi.fn() }
  const router = createMemoryRouter([{ path: '*', element: <Layout /> }], { initialEntries: ['/tools/web-images-to-pdf'] })
  render(<LanguageProvider><JobsContext.Provider value={value}><RouterProvider router={router} /></JobsContext.Provider></LanguageProvider>)
  return router
}

function chooseLanguage(name: string) {
  fireEvent.click(screen.getByRole('button', { name: /^(语言|Language)/ }))
  fireEvent.click(screen.getByRole('menuitemradio', { name }))
}

describe('workspace navigation', () => {
  it('preserves tool input when switching tabs and chooses a neighbour after close', async () => {
    const router = mount()
    const url = 'https://example.test/page'
    fireEvent.change(screen.getByLabelText('Page URL'), { target: { value: url } })
    fireEvent.click(screen.getByRole('link', { name: '工具库' }))
    fireEvent.click(await screen.findByRole('link', { name: /缓存清理/ }))
    await screen.findByRole('heading', { name: 'Cleanup test' })
    fireEvent.click(screen.getByRole('navigation', { name: '已打开的工具' }).querySelector('a')!)
    expect((screen.getByLabelText('Page URL') as HTMLInputElement).value).toBe(url)
    fireEvent.click(screen.getByRole('button', { name: '关闭网页图片转 PDF' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/tools/cache-purge'))
    expect(screen.queryByLabelText('Page URL')).toBeNull()
  })

  it('keeps the draft and busy tab locked when switching languages during capture', async () => {
    mount()
    const url = 'https://example.test/draft'
    fireEvent.change(screen.getByLabelText('Page URL'), { target: { value: url } })
    fireEvent.click(await screen.findByRole('button', { name: 'Begin capture' }))
    expect((screen.getByRole('button', { name: '关闭网页图片转 PDF' }) as HTMLButtonElement).disabled).toBe(true)
    chooseLanguage('English')
    expect((screen.getByLabelText('Page URL') as HTMLInputElement).value).toBe(url)
    expect((screen.getByRole('button', { name: 'Close Web Images to PDF' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Finish capture' }))
    expect((screen.getByRole('button', { name: 'Close Web Images to PDF' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('keeps a manual language across reloads and follows browser changes again in Auto', async () => {
    locale = 'en-US'
    mount()
    await screen.findByRole('link', { name: 'Workspace' })
    chooseLanguage('简体中文')
    cleanup()
    mount()
    await screen.findByRole('link', { name: '工作台' })
    locale = 'zh-CN'
    fireEvent(window, new Event('languagechange'))
    locale = 'fr-FR'
    fireEvent(window, new Event('languagechange'))
    expect(screen.getByRole('link', { name: '工作台' })).toBeTruthy()
    chooseLanguage('自动 / Auto')
    expect(screen.getByRole('link', { name: 'Workspace' })).toBeTruthy()
    locale = 'zh-TW'
    fireEvent(window, new Event('languagechange'))
    expect(screen.getByRole('link', { name: '工作台' })).toBeTruthy()
  })
})
