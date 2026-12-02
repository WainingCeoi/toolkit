import { describe, it, expect } from 'vitest'
import {
  addTorrent,
  applyFilter,
  MB,
  parseMagnetLines,
  retryableSend,
  ruleKey,
  selectionUnder,
  windowedRun,
} from './torrent'
import { ApiError } from './api'
import type { TorrentFileRow, TorrentResolve } from './types/api'

const FILES: TorrentFileRow[] = [
  { index: 1, path: 'Movie.mkv', size: 2_000_000_000, category: 'video' },
  { index: 2, path: 'Sample/sample.mkv', size: 40_000_000, category: 'video' },
  { index: 3, path: 'Movie.chi.srt', size: 45_000, category: 'subtitle' },
  { index: 4, path: 'Screens/01.jpg', size: 300_000, category: 'image' },
]

function torrent(infohash: string, files = FILES, over: Partial<TorrentResolve> = {}): TorrentResolve {
  return { infohash, ready: true, name: infohash, files, state: 'awaiting_selection', ...over }
}

describe('applyFilter', () => {
  it('applies the size floor to video and audio while keeping smaller subtitles', () => {
    const files = [
      ...FILES,
      { index: 5, path: 'Sample.flac', size: 30 * MB, category: 'audio' },
      { index: 6, path: 'Concert.flac', size: 120 * MB, category: 'audio' },
    ]
    expect(applyFilter(files, new Set(['video', 'audio', 'subtitle']), 100 * MB))
      .toEqual([1, 3, 6])
  })
})

describe('parseMagnetLines', () => {
  it('de-duplicates repeated lines within one paste', () => {
    const raw = 'magnet:?xt=urn:btih:aaa\nmagnet:?xt=urn:btih:aaa'
    expect(parseMagnetLines(raw)).toEqual(['magnet:?xt=urn:btih:aaa'])
  })
})

describe('addTorrent', () => {
  it('skips a torrent whose infohash is already under review', () => {
    const once = addTorrent([], torrent('a', FILES, { name: 'first' }))
    const twice = addTorrent(once, torrent('a', FILES, { name: 'second' }))
    expect(twice).toHaveLength(1)
    expect(twice[0]!.name).toBe('first')
  })
})

describe('retryableSend', () => {
  it('does not retry a request BitComet answered and rejected', () => {
    expect(retryableSend(new ApiError('this torrent has no file 7', 400))).toBe(false)
    expect(retryableSend(new ApiError('BitComet no longer has this torrent.', 404))).toBe(false)
  })
})

describe('windowedRun', () => {
  const tick = () => new Promise<void>((r) => setTimeout(r, 0))

  function harness(count: number) {
    const started: number[] = []
    const finish = new Map<number, () => void>()
    const items = Array.from({ length: count }, (_, i) => i)
    const run = (i: number) =>
      new Promise<void>((resolve) => {
        started.push(i)
        finish.set(i, resolve)
      })
    return { items, run, started, finish }
  }

  it('never exceeds the window', async () => {
    const { items, run, started, finish } = harness(25)
    const done = windowedRun(items, run, 10)
    // launched minus released is the live in-flight count.
    let released = 0
    let settledFlag = false
    void done.then(() => {
      settledFlag = true
    })
    while (!settledFlag) {
      expect(started.length - released).toBeLessThanOrEqual(10)
      const next = finish.get(released)
      if (next) {
        next()
        released += 1
      }
      await tick()
    }
    await done
    expect(started).toHaveLength(25)
  })
})

describe('selectionUnder', () => {
  const rules = { overrides: new Map(), categories: new Set(['video']), minMb: 100 }

  it('applies the ticks made under the filter in force', () => {
    const key = ruleKey('a', rules.categories, rules.minMb)
    const overrides = new Map([['a', { key, map: new Map([[1, false], [3, true]]) }]])
    expect(selectionUnder(torrent('a'), { ...rules, overrides })).toEqual(new Set([3]))
  })

  it('drops ticks made under an older filter', () => {
    const stale = ruleKey('a', rules.categories, 200)
    const overrides = new Map([['a', { key: stale, map: new Map([[3, true]]) }]])
    expect(selectionUnder(torrent('a'), { ...rules, overrides })).toEqual(new Set([1]))
  })

  it("never lends one torrent another's ticks", () => {
    const key = ruleKey('a', rules.categories, rules.minMb)
    const overrides = new Map([['a', { key, map: new Map([[1, false]]) }]])
    expect(selectionUnder(torrent('b'), { ...rules, overrides })).toEqual(new Set([1]))
  })
})
