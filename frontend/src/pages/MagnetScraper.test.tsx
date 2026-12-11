import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { JobsContext, type JobsContextValue } from '../jobs'
import MagnetScraper from './MagnetScraper'

const savedConfig = {
  website_url: 'https://videos.example/catalog',
  cutoff_video: 'https://videos.example/watch/old',
  website_url_set: true,
  cutoff_set: true,
}

function response(body: unknown) {
  return new Response(JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json' },
  })
}

function deferredResponse() {
  let resolve!: (value: Response) => void
  const promise = new Promise<Response>((complete) => { resolve = complete })
  return { promise, resolve }
}

function context(jobs: JobsContextValue['jobs'] = {}): JobsContextValue {
  return { jobs, track: vi.fn(async () => null), dismiss: vi.fn() }
}

function completedContext() {
  return context({
    completed: {
      toolPath: '/tools/magnet-scraper',
      snapshot: {
        id: 'completed',
        tool: 'magnet-scraper',
        state: 'done',
        created_at: '2026-10-16T12:00:00Z',
        message: '',
        items: [],
        error: null,
        result: { cutoff_found: true, urls: [], successful: [], failed: [] },
      },
    },
  })
}

function page(value = context()) {
  return <JobsContext.Provider value={value}><MagnetScraper /></JobsContext.Provider>
}

function cutoffInput() {
  return screen.getByLabelText('Last watched video URL') as HTMLInputElement
}

function autoButton() {
  return screen.getByRole('button', { name: /Find new magnet links/ }) as HTMLButtonElement
}

function openSettings() {
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('refreshes an advanced cutoff after a run without replacing unsaved settings', async () => {
  const advancedConfig = { ...savedConfig, cutoff_video: 'https://videos.example/watch/latest' }
  const refresh = deferredResponse()
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response(savedConfig))
    .mockReturnValueOnce(refresh.promise)
  vi.stubGlobal('fetch', fetchMock)
  const view = render(page())
  await waitFor(() => expect(autoButton().disabled).toBe(false))
  openSettings()
  fireEvent.change(cutoffInput(), { target: { value: 'https://videos.example/watch/draft' } })

  view.rerender(page(completedContext()))

  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
  await act(async () => refresh.resolve(response(advancedConfig)))
  expect(cutoffInput().value).toBe('https://videos.example/watch/draft')
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  openSettings()
  expect(cutoffInput().value).toBe(advancedConfig.cutoff_video)
})
