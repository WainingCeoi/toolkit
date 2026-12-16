import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { formatBytes } from '../formatBytes'
import { useToolActive, useToolActivity, useToolBusy } from '../toolHost'
import Button from '../components/Button'
import CodeBox from '../components/CodeBox'
import FileDrop from '../components/FileDrop'
import FolderField from '../components/FolderField'
import ToolHeader from '../components/ToolHeader'
import ProgressPanel, { StatusIcon } from '../components/ProgressPanel'
import ToolIcon from '../components/ToolIcon'
import './links.css'
import Icon from '../components/Icon'
import {
  CATEGORIES,
  DEFAULT_SAVE_DIR,
  addTorrent,
  magnetLink,
  parseMagnetLines,
  retryableSend,
  ruleKey,
  selectionUnder,
  truncateMiddle,
  updateTorrent,
  windowedRun,
} from '../torrent'
import type {
  TorrentDevice,
  TorrentDeviceList,
  TorrentDeviceTest,
  TorrentResolve,
  TorrentStatus,
} from '../types/api'

const labels = new Map(CATEGORIES.map(({ key, label }) => [key, label]))
const steps = ['获取文件列表', '选择文件', '交给 BitComet']
const NO_SELECTION: ReadonlySet<number> = new Set()
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const errMsg = (e: unknown, fallback: string) => (e as Error).message || fallback

// Whole-queue passes a timed-out send gets before it lands in Failed.
const SEND_PASSES = 3
// Waits before pass 2 and 3; the long one lets BitComet finish hash-checking a fresh batch.
const RETRY_WAITS_MS = [5_000, 15_000]
// Sends in flight at once; each answer admits the next (see windowedRun).
const SEND_WINDOW = 10
// Magnets fetching in BitComet at once; the rest of a paste is held here until a slot frees.
const RESOLVE_WINDOW = 10

type SendStage = '排队发送' | '发送中' | '等待重试'

interface Incoming {
  id: number
  label: string
  queued: boolean
}

interface Receipt {
  name: string
  files: number
  device: string
}

interface Retry {
  count: number
  resume: number
  attempt: number
}

function RetryCountdown({ retry }: { retry: Retry }) {
  const visible = useToolActive()
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!visible) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [visible])
  const seconds = Math.max(0, Math.ceil((retry.resume - now) / 1000))
  return <>{retry.count} 项发送超时，{seconds} 秒后进行第 {retry.attempt} / {SEND_PASSES} 次尝试。</>
}

interface Failure {
  hash?: string
  id: string
  magnet: string | null
  reason: string
}

interface DeviceForm {
  id: string | null
  label: string
  url: string
  username: string
  password: string
}

const BLANK_DEVICE: DeviceForm = { id: null, label: '', url: '', username: '', password: '' }

function magnetLabel(uri: string): string {
  return uri.match(/btih:([a-z0-9]+)/i)?.[1]?.slice(0, 12) ?? uri.slice(0, 24)
}

// Memoized: a season pack is thousands of rows, and every page keystroke re-renders.
const FileList = memo(function FileList({
  torrent,
  selected,
  onToggle,
}: {
  torrent: TorrentResolve
  selected: ReadonlySet<number>
  onToggle: (t: TorrentResolve, index: number) => void
}) {
  return (
    <div className="tor-files">
      {torrent.files.map((file) => (
        <label key={file.index} className="tor-file" title={file.path}>
          <input
            type="checkbox"
            checked={selected.has(file.index)}
            onChange={() => onToggle(torrent, file.index)}
          />
          {/* Middle-truncated: the tail carries the extension and episode tag. */}
          <span className="tor-path">{truncateMiddle(file.path, 56)}</span>
          <span className="tor-cat">{labels.get(file.category) ?? file.category}</span>
          <span className="tor-size">{formatBytes(file.size)}</span>
        </label>
      ))}
    </div>
  )
})

export default function TorrentDownloader() {
  const [status, setStatus] = useState<TorrentStatus | null>(null)

  const [devices, setDevices] = useState<TorrentDeviceList | null>(null)
  const [picking, setPicking] = useState(false)
  const [form, setForm] = useState<DeviceForm | null>(null)
  const [testing, setTesting] = useState(false)
  const [tested, setTested] = useState<TorrentDeviceTest | null>(null)
  const [deviceBusy, setDeviceBusy] = useState(false)
  const [deviceError, setDeviceError] = useState<string | null>(null)

  const [magnets, setMagnets] = useState('')
  const [pendingFiles, setPendingFiles] = useState<File[]>([])
  const [staging, setStaging] = useState(false)
  const [incoming, setIncoming] = useState<Incoming[]>([])
  const [adding, setAdding] = useState(false)
  const [discarding, setDiscarding] = useState(false)
  const [confirmDiscard, setConfirmDiscard] = useState(false)

  const [categories, setCategories] = useState<Set<string>>(new Set(['video']))
  const [minMb, setMinMb] = useState(100)
  const [saveDir, setSaveDir] = useState(DEFAULT_SAVE_DIR)

  const [resolved, setResolved] = useState<TorrentResolve[]>([])
  const [resolvingHashes, setResolvingHashes] = useState<Set<string>>(new Set())
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [failures, setFailures] = useState<Failure[]>([])
  // Ticks per infohash, tagged with the rule they were made under; a filter change drops them.
  const [overrides, setOverrides] = useState<
    Map<string, { key: string; map: Map<number, boolean> }>
  >(new Map())

  // Keep the original URI (including trackers) for the source icon and failure recovery.
  const [sources, setSources] = useState<Map<string, string>>(new Map())

  const [sent, setSent] = useState<Receipt[]>([])
  const [batching, setBatching] = useState(false)
  const [sending, setSending] = useState<Map<string, SendStage>>(new Map())
  const [retry, setRetry] = useState<Retry | null>(null)

  // Resolving and sending live in this component, not the job registry; keep the tab open.
  const working = staging || batching || discarding || resolvingHashes.size > 0
  const locked = working || resolved.length > 0
  useToolBusy(working || testing || deviceBusy)

  // Keyed on tab visibility, not mount: keep-alive keeps this page mounted all session.
  const tabActive = useToolActive()
  // Probing a sleeping remote takes seconds; only the newest probe may write status.
  const statusSeq = useRef(0)
  useEffect(() => {
    if (!tabActive) return
    let cancelled = false
    const seq = (statusSeq.current += 1)
    void (async () => {
      const [next, book] = await Promise.all([
        api.torrentStatus().catch(
          (): TorrentStatus => ({ running: false, server: null, detail: null, url: null }),
        ),
        api.torrentDevices().catch(() => null),
      ])
      if (cancelled || seq !== statusSeq.current) return
      setStatus(next)
      setDevices(book)
    })()
    return () => {
      cancelled = true
    }
  }, [tabActive])

  // A save path belongs to one machine, so each device keeps its own.
  const dirsByDevice = useRef<Map<string, string>>(new Map())
  const deviceId = status?.device?.id ?? null

  useEffect(() => {
    if (status === null || deviceId === null) return
    const folders = status.save_folders ?? []
    const fallback = status.is_local === false ? (folders[0] ?? '') : DEFAULT_SAVE_DIR
    setSaveDir(dirsByDevice.current.get(deviceId) ?? fallback)
    // Keyed on the device alone: re-running on every status probe would clobber a typed folder.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deviceId])

  function changeSaveDir(next: string) {
    setSaveDir(next)
    if (deviceId !== null) dirsByDevice.current.set(deviceId, next)
  }

  async function refreshStatus() {
    const seq = (statusSeq.current += 1)
    let next: TorrentStatus
    try {
      next = await api.torrentStatus()
    } catch {
      next = { running: false, server: null, detail: null, url: null }
    }
    if (seq === statusSeq.current) setStatus(next)
  }

  function pushFailure(id: string, magnet: string | null, reason: string, hash?: string) {
    setFailures((prev) => [...prev, { id, magnet, reason, hash }])
  }

  function magnetFor(infohash: string, name?: string | null): string {
    return sources.get(infohash) ?? magnetLink(infohash, name)
  }

  function clearResolving(infohash: string) {
    setResolvingHashes((prev) => {
      const next = new Set(prev)
      next.delete(infohash)
      return next
    })
  }

  // --- DEVICES ---
  async function applyDevices(run: () => Promise<TorrentDeviceList>) {
    setDeviceBusy(true)
    setDeviceError(null)
    try {
      setDevices(await run())
      setForm(null)
      setTested(null)
      await refreshStatus()
    } catch (e) {
      setDeviceError(errMsg(e, '无法切换 BitComet 设备。'))
    } finally {
      setDeviceBusy(false)
    }
  }

  async function testForm() {
    if (form === null) return
    setTesting(true)
    setTested(null)
    try {
      setTested(
        await api.torrentDeviceTest({
          url: form.url,
          username: form.username,
          password: form.password,
          id: form.id ?? undefined,
        }),
      )
    } catch (e) {
      setTested({ ok: false, server: null, detail: errMsg(e, '连接测试失败。'), save_folders: [] })
    } finally {
      setTesting(false)
    }
  }

  function saveForm() {
    if (form === null) return
    const payload = {
      label: form.label,
      url: form.url,
      username: form.username,
      password: form.password,
    }
    void applyDevices(() =>
      form.id === null
        ? api.torrentDeviceAdd(payload)
        : api.torrentDeviceUpdate(form.id, payload),
    )
  }

  function editDevice(device: TorrentDevice) {
    setTested(null)
    setDeviceError(null)
    setForm({
      id: device.id,
      label: device.label,
      url: device.url ?? '',
      username: device.username,
      // Blank means "keep the stored password"; it is never sent to the browser.
      password: '',
    })
  }

  // --- RESOLVE ---
  // A ref so a retry pass sends the ticks as they are now, not as they were at click time.
  const liveSelection = useRef({ overrides, categories, minMb })
  useLayoutEffect(() => {
    liveSelection.current = { overrides, categories, minMb }
  }, [overrides, categories, minMb])

  function selectedFor(t: TorrentResolve): Set<number> {
    return selectionUnder(t, liveSelection.current)
  }

  // Rendered ticks, computed once per torrent: unrelated state must not re-tick every file.
  const selections = useMemo(() => {
    const rules = { overrides, categories, minMb }
    return new Map(resolved.map((t) => [t.infohash, selectionUnder(t, rules)]))
  }, [resolved, overrides, categories, minMb])

  // Discard deletes the task in BitComet, so a poll crossing it 404s; that is not a failure.
  const discarded = useRef<Set<string>>(new Set())

  async function pollUntilReady(infohash: string, magnet: string) {
    discarded.current.delete(infohash)
    for (;;) {
      await sleep(1500)
      if (discarded.current.delete(infohash)) return
      let next: TorrentResolve
      try {
        next = await api.torrentPollResolve(infohash)
      } catch (e) {
        if (discarded.current.delete(infohash)) return
        clearResolving(infohash)
        pushFailure(
          infohash.slice(0, 12),
          magnet,
          errMsg(e, '磁链解析失败。'),
          infohash,
        )
        return
      }
      if (next.state === 'error') {
        clearResolving(infohash)
        pushFailure(
          next.name ?? infohash.slice(0, 12),
          magnet,
          '未收到可用的文件列表，请稍后重新解析磁链。',
          infohash,
        )
        return
      }
      if (next.ready) {
        setResolved((prev) => updateTorrent(prev, next))
        clearResolving(infohash)
        return
      }
    }
  }

  async function resolveAll() {
    const work = [
      ...pendingFiles.map(file => ({ label: file.name, source: file })),
      ...parseMagnetLines(magnets).map(uri => ({ label: magnetLabel(uri), source: uri })),
    ].map((entry, id) => ({ ...entry, id }))
    if (!work.length || !saveDir.trim()) return
    if (!resolved.length) {
      setSent([])
      setFailures([])
      setSources(new Map())
    }
    setAdding(false)
    setPicking(false)
    setStaging(true)
    setMagnets('')
    setPendingFiles([])
    setIncoming(work.map(({ id, label }) => ({ id, label, queued: true })))

    try {
      await windowedRun(work, async ({ source, id, label }) => {
        setIncoming(list => list.map(item => item.id === id ? { ...item, queued: false } : item))
        let out: TorrentResolve
        try {
          out = typeof source === 'string'
            ? await api.torrentResolveMagnet(source, saveDir.trim())
            : await api.torrentResolveFile(source, saveDir.trim())
        } catch (e) {
          pushFailure(label, typeof source === 'string' ? source : null, errMsg(e, '无法获取文件列表。'))
          return
        } finally {
          setIncoming(list => list.filter(item => item.id !== id))
        }

        if (typeof source === 'string') setSources(prev => new Map(prev).set(out.infohash, source))
        setResolved(prev => addTorrent(prev, out))
        if (!out.ready) {
          setResolvingHashes(prev => new Set(prev).add(out.infohash))
          // Keep the window slot occupied until BitComet has fetched the metadata.
          await pollUntilReady(out.infohash, typeof source === 'string' ? source : magnetLink(out.infohash, out.name))
        }
      }, RESOLVE_WINDOW)
    } finally {
      setStaging(false)
    }
  }

  function closeCard(infohash: string) {
    setResolved((prev) => prev.filter((x) => x.infohash !== infohash))
    setOverrides((prev) => {
      const next = new Map(prev)
      next.delete(infohash)
      return next
    })
    setExpanded((prev) => {
      const next = new Set(prev)
      next.delete(infohash)
      return next
    })
  }

  async function sendOne(t: TorrentResolve, final: boolean): Promise<'ok' | 'retry' | 'failed'> {
    const selected = selectedFor(t)
    if (selected.size === 0) return 'ok'
    setSending(prev => new Map(prev).set(t.infohash, '发送中'))
    try {
      await api.torrentSend({
        infohash: t.infohash,
        selected: [...selected].sort((a, b) => a - b),
      })
      const receipt = {
        name: t.name ?? t.infohash.slice(0, 16),
        files: selected.size,
        device: active?.label ?? 'BitComet',
      }
      setSent(prev => [...prev, receipt])
      closeCard(t.infohash)
      return 'ok'
    } catch (e) {
      if (!final && retryableSend(e)) return 'retry'
      pushFailure(
        t.name ?? t.infohash.slice(0, 12),
        magnetFor(t.infohash, t.name),
        errMsg(e, 'BitComet 未接受此任务。'),
        t.infohash,
      )
      // The row stays in the review list so a manual Send needs no re-pasting.
      return 'failed'
    } finally {
      setSending((prev) => {
        const next = new Map(prev)
        next.delete(t.infohash)
        return next
      })
    }
  }

  async function sendPass(queue: TorrentResolve[], final: boolean): Promise<TorrentResolve[]> {
    const again: TorrentResolve[] = []
    setSending(new Map(queue.map(t => [t.infohash, '排队发送'])))
    await windowedRun(queue, async t => {
      if ((await sendOne(t, final)) === 'retry') {
        again.push(t)
        setSending(prev => new Map(prev).set(t.infohash, '等待重试'))
      }
    }, SEND_WINDOW)
    return again
  }

  // A timed-out send usually landed anyway; send is idempotent, so retry passes are safe.
  async function sendBatch(targets: TorrentResolve[]) {
    setBatching(true)
    setConfirmDiscard(false)
    try {
      let queue = targets.filter((t) => t.ready && selectedFor(t).size > 0)
      const hashes = new Set(queue.map(t => t.infohash))
      setFailures(prev => prev.filter(f => !f.hash || !hashes.has(f.hash)))
      for (let pass = 0; pass < SEND_PASSES && queue.length > 0; pass++) {
        const final = pass === SEND_PASSES - 1
        queue = await sendPass(queue, final)
        if (queue.length > 0 && !final) {
          const wait = RETRY_WAITS_MS[pass] ?? 15_000
          setRetry({ resume: Date.now() + wait, count: queue.length, attempt: pass + 2 })
          await sleep(wait)
          setRetry(null)
        }
      }
    } finally {
      setSending(new Map())
      setBatching(false)
      setRetry(null)
    }
  }

  // A staged magnet already runs in BitComet; closing the card alone would leave it downloading.
  async function discardOne(t: TorrentResolve) {
    if (!t.ready) discarded.current.add(t.infohash)
    clearResolving(t.infohash)
    closeCard(t.infohash)
    try {
      await api.torrentDiscard(t.infohash)
    } catch (e) {
      pushFailure(
        t.name ?? t.infohash.slice(0, 12),
        magnetFor(t.infohash, t.name),
        errMsg(e, 'BitComet 未能丢弃此任务。'),
      )
    }
  }

  async function discard(targets: TorrentResolve[]) {
    setConfirmDiscard(false)
    setDiscarding(true)
    try {
      await windowedRun(targets, discardOne, SEND_WINDOW)
    } finally {
      setDiscarding(false)
    }
  }

  function toggleCategory(key: string) {
    setCategories((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const toggleFile = useCallback((t: TorrentResolve, index: number) => {
    const { categories: cats, minMb: floor } = liveSelection.current
    const key = ruleKey(t.infohash, cats, floor)
    const current = selectionUnder(t, liveSelection.current)
    setOverrides((prev) => {
      const entry = prev.get(t.infohash)
      const map = new Map(entry && entry.key === key ? entry.map : [])
      map.set(index, !current.has(index))
      const next = new Map(prev)
      next.set(t.infohash, { key, map })
      return next
    })
  }, [])

  function setAllFiles(t: TorrentResolve, on: boolean) {
    const key = ruleKey(t.infohash, categories, minMb)
    setOverrides((prev) => {
      const next = new Map(prev)
      next.set(t.infohash, { key, map: new Map(t.files.map((f) => [f.index, on])) })
      return next
    })
  }

  function toggleExpanded(infohash: string) {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(infohash)) next.delete(infohash)
      else next.add(infohash)
      return next
    })
  }

  const bitcometDown = status !== null && !status.running
  const nothingToResolve = parseMagnetLines(magnets).length === 0 && pendingFiles.length === 0
  const noDestination = !saveDir.trim()
  const readyCount = resolved.filter(
    (t) => t.ready && (selections.get(t.infohash) ?? NO_SELECTION).size > 0,
  ).length
  const active = status?.device ?? devices?.devices.find((d) => d.id === devices.active) ?? null
  const remote = status?.is_local === false
  const folders = status?.save_folders ?? []
  const copyableFailures = failures.filter((f) => f.magnet !== null)


  const hasBatch = working || resolved.length > 0 || failures.length > 0 || sent.length > 0
  const queued = incoming.filter(item => item.queued).length
  const fetching = resolvingHashes.size + incoming.length - queued
  const failedHashes = new Set(failures.map(f => f.hash))
  const ready = resolved.filter(t => t.ready && !failedHashes.has(t.infohash))
  const toSend = ready.filter(t => selections.get(t.infohash)?.size).length
  const toChoose = ready.length - toSend
  const showInputs = !hasBatch || adding
  const taskStatus = !hasBatch ? null : working ? 'running'
    : failures.length ? (ready.length || sent.length ? 'partial' : 'failed')
    : resolved.length ? 'waiting' : 'done'
  const title = discarding ? '正在丢弃未发送的任务'
    : batching ? (retry ? '等待重试' : `正在发送至 BitComet · ${sending.size} 项待处理`)
    : staging ? `获取文件列表 · ${fetching} 项处理中` + (queued ? `，${queued} 项排队` : '')
    : [
      sent.length && `${sent.length} 项已交给 BitComet`,
      toSend && `${toSend} 项待发送`,
      toChoose && `${toChoose} 项待选文件`,
      failures.length && `${failures.length} 项失败`,
    ].filter(Boolean).join('，') || '等待选择文件'
  const detail = discarding ? '已交给 BitComet 的任务将继续下载。'
    : retry ? <RetryCountdown key={retry.attempt} retry={retry} />
    : batching ? `每次最多同时发送 ${SEND_WINDOW} 项。后续下载进度请在 BitComet 中查看。`
    : staging ? `每次最多同时获取 ${RESOLVE_WINDOW} 项。磁链可能已经开始下载。`
    : failures.length ? '请核对失败原因。未发送的任务可以重新选择文件或丢弃。'
    : resolved.length ? '展开任务勾选文件。获取文件列表时，BitComet 可能已开始下载磁链。'
    : '请在 BitComet 中查看下载进度和保存位置。'
  useToolActivity(taskStatus, title, active?.label ?? 'BitComet')

  return (
    <div>
      <ToolHeader slug="torrent-downloader" />
      <div className="links-stack">
        {taskStatus && (
          <ProgressPanel status={taskStatus} title={title} detail={detail}
            steps={staging || batching || resolved.length ? steps : undefined}
            step={batching ? 2 : staging ? 0 : 1}
            actions={!working && (
              <Button size="sm" aria-expanded={adding} onClick={() => setAdding(!adding)}>
                {adding ? '收起输入' : locked ? '继续添加' : '新建任务'}
              </Button>
            )} />
        )}
        <div className="row">
          <ToolIcon slug="torrent-downloader" size={32} />
          <div className="grow">
            <strong>{active?.label ?? 'BitComet'}</strong>
            <small>{!status ? '正在连接…' : status.running ? '已连接' : '未连接'}{status?.url && ` · ${status.url}`}</small>
          </div>
          {locked ? (
            <span className="hint">{saveDir}</span>
          ) : (
            <Button size="sm" onClick={() => setPicking(!picking)} aria-expanded={picking}>
              {picking ? '完成' : '切换设备'}
            </Button>
          )}
          {status?.url && (
            <Button size="sm" variant="ghost" onClick={() => window.open(status.url!, '_blank', 'noopener')}>
              <Icon name="monitor" size={15} /> 打开 BitComet
            </Button>
          )}
          {bitcometDown && <Button size="sm" onClick={refreshStatus}>重新连接</Button>}
        </div>
        {picking && (
          <div className="links-settings">
            <h2>下载设备</h2>
            <p className="hint">远程连接使用目标设备的 BitComet Web UI 用户名和密码。切换设备会影响所有客户端。</p>
            <div className="tor-device-list">
              {devices?.devices.map((device) => (
                <label
                  key={device.id}
                  className={`tor-device-row${device.id === devices.active ? ' active' : ''}`}
                >
                  <input
                    type="radio"
                    name="bitcomet-device"
                    checked={device.id === devices.active}
                    disabled={deviceBusy || testing}
                    onChange={() => void applyDevices(() => api.torrentDeviceSelect(device.id))}
                  />
                  <span className="grow" style={{ minWidth: 0 }}>
                    <span className="tor-device-name">{device.label}</span>
                    <br />
                    <span className="tor-device-url">
                      {device.is_local ? '本机 · 从 BitComet 读取设置' : device.url}
                    </span>
                  </span>
                  {!device.is_local && (
                    <>
                      <Button size="sm" variant="ghost" onClick={() => editDevice(device)}>
                        编辑
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={deviceBusy || testing}
                        onClick={() => void applyDevices(() => api.torrentDeviceRemove(device.id))}
                      >
                        移除
                      </Button>
                    </>
                  )}
                </label>
              ))}
            </div>

            {form === null ? (
              <Button size="sm" onClick={() => setForm({ ...BLANK_DEVICE })}>
                添加设备
              </Button>
            ) : (
              <div className="tor-form">
                <div className="tor-title">{form.id === null ? '添加设备' : '编辑设备'}</div>
                <div className="field">
                  <label htmlFor="dev-url">地址</label>
                  <input
                    id="dev-url"
                    className="control"
                    value={form.url}
                    placeholder="192.168.1.50:19377"
                    spellCheck={false}
                    onChange={(e) => setForm({ ...form, url: e.target.value })}
                  />
                  <p className="hint">
                    填写主机和端口或完整的 http:// 地址，默认端口为 19377。
                  </p>
                </div>
                <div className="row">
                  <div className="field grow">
                    <label htmlFor="dev-user">Web UI 用户名</label>
                    <input
                      id="dev-user"
                      className="control"
                      value={form.username}
                      spellCheck={false}
                      autoComplete="off"
                      onChange={(e) => setForm({ ...form, username: e.target.value })}
                    />
                  </div>
                  <div className="field grow">
                    <label htmlFor="dev-pass">Web UI 密码</label>
                    <input
                      id="dev-pass"
                      className="control"
                      type="password"
                      value={form.password}
                      autoComplete="new-password"
                      placeholder={form.id === null ? '' : '留空保留原密码'}
                      onChange={(e) => setForm({ ...form, password: e.target.value })}
                    />
                  </div>
                </div>
                <div className="field">
                  <label htmlFor="dev-label">设备名称（可选）</label>
                  <input
                    id="dev-label"
                    className="control"
                    value={form.label}
                    placeholder="客厅 NAS"
                    onChange={(e) => setForm({ ...form, label: e.target.value })}
                  />
                </div>

                <div className="row">
                  <Button size="sm" loading={testing} disabled={!form.url || deviceBusy} onClick={() => void testForm()}>
                    测试连接
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    loading={deviceBusy}
                    disabled={!form.url || !form.username || testing}
                    onClick={saveForm}
                  >
                    {form.id === null ? '添加并启用' : '保存'}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => { setForm(null); setTested(null) }}>
                    取消
                  </Button>
                </div>

                {tested && (
                  <div className={`note ${tested.ok ? 'ok' : 'error'}`}>
                    {tested.ok ? (
                      <>
                        已连接 {tested.server}。
                        {tested.save_folders.length > 0
                          ? `下载目录 · ${tested.save_folders.join(', ')}`
                          : '该设备尚未设置下载目录。'}
                      </>
                    ) : (
                      tested.detail
                    )}
                  </div>
                )}
              </div>
            )}
            {deviceError && <div className="note error">{deviceError}</div>}
          </div>
        )}

        {bitcometDown && (
          <div className="note error">
            {status?.detail ?? '无法连接 BitComet，请启动客户端并打开远程访问。'}
          </div>
        )}

        {showInputs && (
          <div>
            {!locked && (
              <>
                {/* The folder picker browses this Mac, the wrong filesystem for a remote BitComet. */}
                {remote ? (
                  <div className="field">
                    <label htmlFor="savedir">保存到（{active?.label ?? '远程设备'}）</label>
                    <input
                      id="savedir"
                      className="control"
                      value={saveDir}
                      list="tor-remote-folders"
                      spellCheck={false}
                      placeholder={folders[0] ?? '/volume1/downloads'}
                      onChange={(e) => changeSaveDir(e.target.value)}
                    />
                    <datalist id="tor-remote-folders">
                      {folders.map((folder) => (
                        <option key={folder} value={folder} />
                      ))}
                    </datalist>
                    <p className="hint">
                      {folders.length > 0
                        ? `目标设备的下载目录 · ${folders.join('、')}`
                        : '填写远程设备上的完整路径。'}
                    </p>
                  </div>
                ) : (
                  <FolderField label="保存到" value={saveDir} onChange={changeSaveDir} />
                )}
              </>
            )}
            <div className="links-columns">
              <div className="field">
                <label htmlFor="magnets">磁链</label>
                <textarea id="magnets" className="control" rows={5} value={magnets}
                  placeholder={'每行一条，自动去除重复链接\nmagnet:?xt=urn:btih:…'}
                  onChange={e => setMagnets(e.target.value)} spellCheck={false} />
              </div>
              <div className="field">
                <span className="label">种子文件</span>
                <FileDrop accept=".torrent,application/x-bittorrent" files={pendingFiles}
                  onChange={setPendingFiles} hint="拖放种子文件，或点击选择" />
              </div>
            </div>
            <div className="row">
              <Button variant="primary" loading={staging}
                disabled={!status?.running || working || testing || deviceBusy || nothingToResolve || noDestination}
                onClick={resolveAll}>获取文件列表</Button>
              <span className="hint grow">{noDestination
                ? '请先填写目标设备上的保存路径。'
                : '添加后锁定保存目录。磁链可能直接开始下载，新种子文件默认暂停。'}</span>
            </div>
          </div>
        )}

        {(showInputs || resolved.length > 0) && (
          <details className="expander">
            <summary>默认勾选 · {[...categories].map(c => labels.get(c)).join('、') || '无'}
              {(categories.has('video') || categories.has('audio')) && ` · 音视频 ≥ ${minMb} MB`}</summary>
            <div className="body">
              <div className="row" role="group" aria-label="文件类型">
                {CATEGORIES.map(category => (
                  <label key={category.key} className="check">
                    <input type="checkbox" checked={categories.has(category.key)}
                      onChange={() => toggleCategory(category.key)} disabled={batching} />
                    {category.label}
                  </label>
                ))}
              </div>
              <div className="row">
                <label htmlFor="minmb">音视频最小体积</label>
                <input id="minmb" type="number" min={0} className="control links-number"
                  disabled={batching} value={minMb} onChange={e => setMinMb(Math.max(0, Number(e.target.value) || 0))} />
                <span>MB</span>
              </div>
              <p className="hint">最小体积只影响音视频。更改规则会重新计算所有未发送任务的勾选。</p>
            </div>
          </details>
        )}

        {(resolved.length > 0 || incoming.length > 0) && (
          <section className="links-list">
            <div className="row">
              <h2 className="grow">任务列表</h2>
              <Button size="sm" disabled={working} onClick={() => setConfirmDiscard(true)}>
                丢弃未发送项
              </Button>
              <Button size="sm" variant="primary" disabled={!readyCount || batching || discarding || bitcometDown}
                loading={batching} onClick={() => void sendBatch(resolved)}>发送 {readyCount} 项至 BitComet</Button>
            </div>
            {confirmDiscard && (
              <div className="note warn row" role="alert">
                <span className="grow">将丢弃 {resolved.length} 项未发送任务，已下载文件会保留。</span>
                <Button size="sm" variant="danger" disabled={working} onClick={() => void discard(resolved)}>确认丢弃</Button>
                <Button size="sm" onClick={() => setConfirmDiscard(false)}>取消</Button>
              </div>
            )}
            {resolved.map(t => {
              const selected = selections.get(t.infohash) ?? NO_SELECTION
              const bytes = t.files.reduce((sum, f) => sum + (selected.has(f.index) ? f.size : 0), 0)
              const fetching = resolvingHashes.has(t.infohash)
              const open = expanded.has(t.infohash)
              const name = t.name ?? t.infohash.slice(0, 16)
              const stage = sending.get(t.infohash)
              const failed = failedHashes.has(t.infohash)
              const rowStatus = stage || fetching ? 'running' : failed || !t.ready ? 'failed' : 'waiting'
              const rowLabel = stage || (fetching ? '获取文件列表' : !t.ready ? '解析失败' : failed ? '发送失败'
                : selected.size > 0 ? '待发送' : '待选文件')
              return (
                <div key={t.infohash}>
                  <div className="links-row">
                    <button type="button" className="tor-toggle" disabled={!t.ready} aria-expanded={open}
                      aria-controls={open ? `tor-body-${t.infohash}` : undefined}
                      onClick={() => toggleExpanded(t.infohash)}>
                      <ToolIcon slug={sources.has(t.infohash) ? 'magnet-scraper' : 'torrent-downloader'} size={32} />
                      <span className="grow">
                        <strong title={name}>{truncateMiddle(name, 60)}</strong>
                        {t.ready && <small>已选 {selected.size} / {t.files.length} 个文件 · {formatBytes(bytes)}</small>}
                      </span>
                      {t.ready && <Icon name="chevron" size={14} />}
                    </button>
                    <span className={`tor-state status-${rowStatus}`}><StatusIcon status={rowStatus} />{rowLabel}</span>
                    {t.ready && (
                      <Button size="sm" disabled={!selected.size || batching || discarding || bitcometDown}
                        onClick={() => void sendBatch([t])}>{failed ? '重新发送' : '发送此项'}</Button>
                    )}
                    <Button size="sm" variant="ghost" disabled={batching || discarding}
                      onClick={() => void discard([t])}>丢弃</Button>
                  </div>
                  {open && t.ready && (
                    <fieldset className="tor-body" disabled={batching || discarding} id={`tor-body-${t.infohash}`}>
                      <div className="row">
                        <Button size="sm" variant="ghost" onClick={() => setAllFiles(t, true)}>全选</Button>
                        <Button size="sm" variant="ghost" onClick={() => setAllFiles(t, false)}>取消全选</Button>
                        {!selected.size && <span className="hint">至少勾选一个文件才能发送。</span>}
                      </div>
                      <FileList torrent={t} selected={selected} onToggle={toggleFile} />
                    </fieldset>
                  )}
                </div>
              )
            })}
            {incoming.map(item => (
              <div className="links-row" key={item.id}>
                <span className="grow">{item.label}</span>
                <span className="tor-state">
                  <StatusIcon status={item.queued ? 'waiting' : 'running'} />
                  {item.queued ? '排队中' : '获取文件列表'}
                </span>
              </div>
            ))}
          </section>
        )}

        {failures.length > 0 && (
          <section className="links-list">
            <div className="row">
              <h2 className="grow">失败 · {failures.length} 项</h2>
              <Button size="sm" variant="ghost" onClick={() => setFailures([])}>清空失败记录</Button>
            </div>
            {failures.map((f, i) => (
              <div key={i} className="links-row">
                <strong>{truncateMiddle(f.id, 60)}</strong>
                <span>{f.reason}</span>
              </div>
            ))}
            {copyableFailures.length > 0 && (
              <div>
                <h2>失败的磁链</h2>
                <CodeBox text={copyableFailures.map(f => f.magnet).join('\n')} />
              </div>
            )}
          </section>
        )}
        {sent.length > 0 && (
          <section className="links-list">
            <h2>已交给 BitComet · {sent.length} 项</h2>
            {sent.map((receipt, i) => (
              <div className="links-row" key={i}>
                <StatusIcon status="done" />
                <strong className="grow">{receipt.name}</strong>
                <span>{receipt.device} · {receipt.files} 个文件</span>
              </div>
            ))}
          </section>
        )}
      </div>
    </div>
  )
}
