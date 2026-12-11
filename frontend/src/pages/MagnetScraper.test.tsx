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

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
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

function sourceInput() {
  return screen.getByLabelText('Source website') as HTMLInputElement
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

it('keeps edits after a failed save and prevents concurrent saves or automatic runs', async () => {
  const save = deferredResponse()
  const updated = { ...savedConfig, cutoff_video: 'https://videos.example/watch/new' }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response(savedConfig))
    .mockReturnValueOnce(save.promise)
    .mockResolvedValueOnce(response(updated))
  vi.stubGlobal('fetch', fetchMock)
  render(page())
  await waitFor(() => expect(autoButton().disabled).toBe(false))
  openSettings()
  fireEvent.change(cutoffInput(), { target: { value: updated.cutoff_video } })
  fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))

  expect(sourceInput().disabled).toBe(true)
  expect(cutoffInput().disabled).toBe(true)
  expect((screen.getByRole('button', { name: 'Save settings' }) as HTMLButtonElement).disabled).toBe(true)
  expect((screen.getByRole('button', { name: 'Cancel' }) as HTMLButtonElement).disabled).toBe(true)
  expect(autoButton().disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))
  expect(fetchMock).toHaveBeenCalledTimes(2)

  await act(async () => save.resolve(response({ detail: 'Could not save settings' }, 500)))
  expect((await screen.findByRole('alert')).textContent).toContain('Could not save settings')
  expect(sourceInput().disabled).toBe(false)
  expect(cutoffInput().value).toBe(updated.cutoff_video)
  fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))

  await screen.findByRole('status')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(fetchMock).toHaveBeenCalledTimes(3)
  expect(cutoffInput().value).toBe(updated.cutoff_video)
  expect(autoButton().disabled).toBe(false)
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

it('keeps saved settings when an overlapping refresh returns older values', async () => {
  const save = deferredResponse()
  const refresh = deferredResponse()
  const updated = {
    ...savedConfig,
    website_url: 'https://new.example/catalog',
    cutoff_video: 'https://new.example/watch/latest',
  }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response(savedConfig))
    .mockReturnValueOnce(save.promise)
    .mockReturnValueOnce(refresh.promise)
  vi.stubGlobal('fetch', fetchMock)
  const view = render(page())
  await waitFor(() => expect(autoButton().disabled).toBe(false))
  openSettings()
  fireEvent.change(sourceInput(), { target: { value: updated.website_url } })
  fireEvent.change(cutoffInput(), { target: { value: updated.cutoff_video } })
  fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))

  view.rerender(page(completedContext()))
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
  await act(async () => save.resolve(response(updated)))
  await act(async () => refresh.resolve(response(savedConfig)))

  expect(sourceInput().value).toBe(updated.website_url)
  expect(cutoffInput().value).toBe(updated.cutoff_video)
  expect(screen.getByText('Settings saved. Changes apply to your next automatic run.').getAttribute('role')).toBe('status')
  expect(autoButton().disabled).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  openSettings()
  expect(sourceInput().value).toBe(updated.website_url)
  expect(cutoffInput().value).toBe(updated.cutoff_video)
})
