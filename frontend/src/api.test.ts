import { describe, it, expect, vi } from 'vitest'
import { api } from './api'

describe('api helpers', () => {
  it('posts a magnet as form data, not JSON', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ infohash: 'abc', ready: false, files: [] }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await api.torrentResolveMagnet('magnet:?xt=urn:btih:abc', '~/Movies')

    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/torrent/resolve')
    expect(opts.body).toBeInstanceOf(FormData)
    expect((opts.body as FormData).get('magnet')).toBe('magnet:?xt=urn:btih:abc')
    expect((opts.body as FormData).get('save_dir')).toBe('~/Movies')
    vi.unstubAllGlobals()
  })

  it('sends the selection as JSON on send', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ infohash: 'abc', task_id: '1001', name: 'X' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await api.torrentSend({ infohash: 'abc', selected: [1, 3] })

    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/torrent')
    // No save_dir: it travels with /resolve.
    expect(JSON.parse(opts.body)).toEqual({ infohash: 'abc', selected: [1, 3] })
    vi.unstubAllGlobals()
  })
})
