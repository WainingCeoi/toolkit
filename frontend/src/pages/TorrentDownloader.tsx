import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import { counted, useI18n } from '../i18n'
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
  DEFAULT_SAVE_DIR,
  addTorrent,
  categoryLabels,
  chineseTorrentError,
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

type SendStage = 'queued' | 'sending' | 'retry'

interface Incoming {
  id: number
  label: string
  queued: boolean
}

interface Receipt {
  name: string
  files: number
  device: string | null
}

interface Retry {
  count: number
  resume: number
  attempt: number
}

function RetryCountdown({ retry }: { retry: Retry }) {
  const { t } = useI18n()
  const visible = useToolActive()
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!visible) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [visible])
  const seconds = Math.max(0, Math.ceil((retry.resume - now) / 1000))
  return t(
    `${retry.count} 项发送超时，${seconds} 秒后进行第 ${retry.attempt} / ${SEND_PASSES} 次尝试。`,
    `${counted(retry.count, 'request')} timed out. Attempt ${retry.attempt} of ${SEND_PASSES} starts in ${counted(seconds, 'second')}.`,
  )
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
  const { t } = useI18n()
  const labels = categoryLabels(t)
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
  const { t: tr, language, errorText } = useI18n()
  const describe = (message: string) => language === 'zh' ? chineseTorrentError(errorText(message)) : message
  const labels = categoryLabels(tr)
  const steps = [tr('获取文件列表', 'Get file lists'), tr('选择文件', 'Select files'), tr('交给 BitComet', 'Send to BitComet')]
  const stageLabels = {
    queued: tr('排队发送', 'Queued to send'), sending: tr('发送中', 'Sending'), retry: tr('等待重试', 'Waiting to retry'),
  }
  const thisMac = tr('本机', 'This Mac')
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
      setDeviceError(errMsg(e, 'Could not switch BitComet devices.'))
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
      setTested({ ok: false, server: null, detail: errMsg(e, 'Connection test failed.'), save_folders: [] })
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
          errMsg(e, 'Could not resolve the magnet link.'),
          infohash,
        )
        return
      }
      if (next.state === 'error') {
        clearResolving(infohash)
        pushFailure(
          next.name ?? infohash.slice(0, 12),
          magnet,
          'No file list received. Try resolving this magnet link again later.',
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
          pushFailure(label, typeof source === 'string' ? source : null, errMsg(e, 'Could not load the file list.'))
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
    setSending(prev => new Map(prev).set(t.infohash, 'sending'))
    try {
      await api.torrentSend({
        infohash: t.infohash,
        selected: [...selected].sort((a, b) => a - b),
      })
      const receipt = {
        name: t.name ?? t.infohash.slice(0, 16),
        files: selected.size,
        device: active?.is_local ? null : active?.label ?? 'BitComet',
      }
      setSent(prev => [...prev, receipt])
      closeCard(t.infohash)
      return 'ok'
    } catch (e) {
      if (!final && retryableSend(e)) return 'retry'
      pushFailure(
        t.name ?? t.infohash.slice(0, 12),
        magnetFor(t.infohash, t.name),
        errMsg(e, 'BitComet did not accept this task.'),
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
    setSending(new Map(queue.map(t => [t.infohash, 'queued'])))
    await windowedRun(queue, async t => {
      if ((await sendOne(t, final)) === 'retry') {
        again.push(t)
        setSending(prev => new Map(prev).set(t.infohash, 'retry'))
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
        errMsg(e, 'BitComet could not discard this task.'),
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
  const deviceLabel = active?.is_local ? thisMac : active?.label ?? 'BitComet'
  const title = discarding ? tr('正在丢弃未发送的任务', 'Discarding unsent tasks')
    : batching ? (retry ? stageLabels.retry : tr(`正在发送至 BitComet · ${sending.size} 项待处理`,
      `Sending to BitComet · ${sending.size} remaining`))
    : staging ? tr(`获取文件列表 · ${fetching} 项处理中`, `Getting file lists · ${fetching} in progress`)
      + (queued ? tr(`，${queued} 项排队`, `, ${queued} queued`) : '')
    : [
      sent.length && tr(`${sent.length} 项已交给 BitComet`, `${sent.length} sent to BitComet`),
      toSend && tr(`${toSend} 项待发送`, `${toSend} ready to send`),
      toChoose && tr(`${toChoose} 项待选文件`, `${toChoose} awaiting selection`),
      failures.length && tr(`${failures.length} 项失败`, `${failures.length} failed`),
    ].filter(Boolean).join(tr('，', ', ')) || tr('等待选择文件', 'Waiting for file selection')
  const detail = discarding ? tr('已交给 BitComet 的任务将继续下载。', 'Tasks sent to BitComet will keep downloading.')
    : retry ? <RetryCountdown key={retry.attempt} retry={retry} />
    : batching ? tr(`每次最多同时发送 ${SEND_WINDOW} 项。后续下载进度请在 BitComet 中查看。`,
      `Sending up to ${SEND_WINDOW} tasks at a time. Track downloads in BitComet.`)
    : staging ? tr(`每次最多同时获取 ${RESOLVE_WINDOW} 项。磁链可能已经开始下载。`,
      `Getting up to ${RESOLVE_WINDOW} file lists at a time. Magnet downloads may already be running.`)
    : failures.length ? tr('请核对失败原因。未发送的任务可以重新选择文件或丢弃。',
      'Review the errors below. Change your file selection or discard unsent tasks.')
    : resolved.length ? tr('展开任务勾选文件。获取文件列表时，BitComet 可能已开始下载磁链。',
      'Expand a task to select files. BitComet may start magnet downloads while retrieving file lists.')
    : tr('请在 BitComet 中查看下载进度和保存位置。', 'Check download progress and locations in BitComet.')
  useToolActivity(taskStatus, title, deviceLabel)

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
                {adding ? tr('收起输入', 'Hide input') : locked ? tr('继续添加', 'Add more') : tr('新建任务', 'New task')}
              </Button>
            )} />
        )}
        <div className="row">
          <ToolIcon slug="torrent-downloader" size={32} />
          <div className="grow">
            <strong>{deviceLabel}</strong>
            <small>{!status ? tr('正在连接…', 'Connecting…') : status.running ? tr('已连接', 'Connected') : tr('未连接', 'Disconnected')}{status?.url && ` · ${status.url}`}</small>
          </div>
          {locked ? (
            <span className="hint">{saveDir}</span>
          ) : (
            <Button size="sm" onClick={() => setPicking(!picking)} aria-expanded={picking}>
              {picking ? tr('完成', 'Done') : tr('切换设备', 'Switch device')}
            </Button>
          )}
          {status?.url && (
            <Button size="sm" variant="ghost" onClick={() => window.open(status.url!, '_blank', 'noopener')}>
              <Icon name="monitor" size={15} /> {tr('打开 BitComet', 'Open BitComet')}
            </Button>
          )}
          {bitcometDown && <Button size="sm" onClick={refreshStatus}>{tr('重新连接', 'Reconnect')}</Button>}
        </div>
        {picking && (
          <div className="links-settings">
            <h2>{tr('下载设备', 'Download devices')}</h2>
            <p className="hint">{tr('远程连接使用目标设备的 BitComet Web UI 用户名和密码。切换设备会影响所有客户端。', 'Use the BitComet Web UI credentials for the remote device. Switching devices affects all clients.')}</p>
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
                    <span className="tor-device-name">{device.is_local ? thisMac : device.label}</span>
                    <br />
                    <span className="tor-device-url">
                      {device.is_local ? tr('从 BitComet 读取设置', 'Uses your BitComet settings') : device.url}
                    </span>
                  </span>
                  {!device.is_local && (
                    <>
                      <Button size="sm" variant="ghost" onClick={() => editDevice(device)}>
                        {tr('编辑', 'Edit')}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={deviceBusy || testing}
                        onClick={() => void applyDevices(() => api.torrentDeviceRemove(device.id))}
                      >
                        {tr('移除', 'Remove')}
                      </Button>
                    </>
                  )}
                </label>
              ))}
            </div>

            {form === null ? (
              <Button size="sm" onClick={() => setForm({ ...BLANK_DEVICE })}>
                {tr('添加设备', 'Add device')}
              </Button>
            ) : (
              <div className="tor-form">
                <div className="tor-title">{form.id === null ? tr('添加设备', 'Add device') : tr('编辑设备', 'Edit device')}</div>
                <div className="field">
                  <label htmlFor="dev-url">{tr('地址', 'Address')}</label>
                  <input
                    id="dev-url"
                    className="control"
                    value={form.url}
                    placeholder="192.168.1.50:19377"
                    spellCheck={false}
                    onChange={(e) => setForm({ ...form, url: e.target.value })}
                  />
                  <p className="hint">
                    {tr('填写主机和端口或完整的 http:// 地址，默认端口为 19377。', 'Enter a host and port or the full http:// URL. The default port is 19377.')}
                  </p>
                </div>
                <div className="row">
                  <div className="field grow">
                    <label htmlFor="dev-user">{tr('Web UI 用户名', 'Web UI username')}</label>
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
                    <label htmlFor="dev-pass">{tr('Web UI 密码', 'Web UI password')}</label>
                    <input
                      id="dev-pass"
                      className="control"
                      type="password"
                      value={form.password}
                      autoComplete="new-password"
                      placeholder={form.id === null ? '' : tr('留空保留原密码', 'Leave blank to keep password')}
                      onChange={(e) => setForm({ ...form, password: e.target.value })}
                    />
                  </div>
                </div>
                <div className="field">
                  <label htmlFor="dev-label">{tr('设备名称（可选）', 'Device name (optional)')}</label>
                  <input
                    id="dev-label"
                    className="control"
                    value={form.label}
                    placeholder={tr('客厅 NAS', 'Living room NAS')}
                    onChange={(e) => setForm({ ...form, label: e.target.value })}
                  />
                </div>

                <div className="row">
                  <Button size="sm" loading={testing} disabled={!form.url || deviceBusy} onClick={() => void testForm()}>
                    {tr('测试连接', 'Test connection')}
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    loading={deviceBusy}
                    disabled={!form.url || !form.username || testing}
                    onClick={saveForm}
                  >
                    {form.id === null ? tr('添加并启用', 'Add and activate') : tr('保存', 'Save')}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => { setForm(null); setTested(null) }}>
                    {tr('取消', 'Cancel')}
                  </Button>
                </div>

                {tested && (
                  <div className={`note ${tested.ok ? 'ok' : 'error'}`}>
                    {tested.ok ? (
                      <>
                        {tr(`已连接 ${tested.server ?? 'BitComet'}。`, `Connected to ${tested.server ?? 'BitComet'}. `)}
                        {tested.save_folders.length > 0
                          ? tr(`下载目录 · ${tested.save_folders.join(', ')}`, `Download folders · ${tested.save_folders.join(', ')}`)
                          : tr('该设备尚未设置下载目录。', 'No download folders configured on this device.')}
                      </>
                    ) : (
                      describe(tested.detail || 'Connection test failed.')
                    )}
                  </div>
                )}
              </div>
            )}
            {deviceError && <div className="note error">{describe(deviceError)}</div>}
          </div>
        )}

        {bitcometDown && (
          <div className="note error">
            {status?.detail ? describe(status.detail) : tr('无法连接 BitComet，请启动客户端并打开远程访问。', 'Cannot connect to BitComet. Start the app and enable remote access.')}
          </div>
        )}

        {showInputs && (
          <div>
            {!locked && (
              <>
                {/* The folder picker browses this Mac, the wrong filesystem for a remote BitComet. */}
                {remote ? (
                  <div className="field">
                    <label htmlFor="savedir">{tr(`保存到（${active?.label ?? '远程设备'}）`, `Save to (${active?.label ?? 'remote device'})`)}</label>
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
                        ? tr(`目标设备的下载目录 · ${folders.join('、')}`, `Remote download folders · ${folders.join(', ')}`)
                        : tr('填写远程设备上的完整路径。', 'Enter the full path on the remote device.')}
                    </p>
                  </div>
                ) : (
                  <FolderField label={tr('保存到', 'Save to')} value={saveDir} onChange={changeSaveDir} />
                )}
              </>
            )}
            <div className="links-columns">
              <div className="field">
                <label htmlFor="magnets">{tr('磁链', 'Magnet links')}</label>
                <textarea id="magnets" className="control" rows={5} value={magnets}
                  placeholder={tr('每行一条，自动去除重复链接\nmagnet:?xt=urn:btih:…', 'One per line. Duplicates are removed automatically.\nmagnet:?xt=urn:btih:…')}
                  onChange={e => setMagnets(e.target.value)} spellCheck={false} />
              </div>
              <div className="field">
                <span className="label">{tr('种子文件', 'Torrent files')}</span>
                <FileDrop accept=".torrent,application/x-bittorrent" files={pendingFiles}
                  onChange={setPendingFiles} hint={tr('拖放种子文件，或点击选择', 'Drop torrent files or click to browse')} />
              </div>
            </div>
            <div className="row">
              <Button variant="primary" loading={staging}
                disabled={!status?.running || working || testing || deviceBusy || nothingToResolve || noDestination}
                onClick={resolveAll}>{tr('获取文件列表', 'Get file lists')}</Button>
              <span className="hint grow">{noDestination
                ? tr('请先填写目标设备上的保存路径。', 'Enter a download path on the target device first.')
                : tr('添加后锁定保存目录。磁链可能直接开始下载，新种子文件默认暂停。', 'The download folder locks after you add tasks. Magnet links may start downloading immediately. New torrent files start paused.')}</span>
            </div>
          </div>
        )}

        {(showInputs || resolved.length > 0) && (
          <details className="expander">
            <summary>{tr('默认勾选', 'Default selection')} · {[...categories].map(c => labels.get(c)).join(tr('、', ', ')) || tr('无', 'None')}
              {(categories.has('video') || categories.has('audio')) && tr(` · 音视频 ≥ ${minMb} MB`, ` · Audio and video ≥ ${minMb} MB`)}</summary>
            <div className="body">
              <div className="row" role="group" aria-label={tr('文件类型', 'File types')}>
                {[...labels].map(([key, label]) => (
                  <label key={key} className="check">
                    <input type="checkbox" checked={categories.has(key)}
                      onChange={() => toggleCategory(key)} disabled={batching} />
                    {label}
                  </label>
                ))}
              </div>
              <div className="row">
                <label htmlFor="minmb">{tr('音视频最小体积', 'Minimum audio and video size')}</label>
                <input id="minmb" type="number" min={0} className="control links-number"
                  disabled={batching} value={minMb} onChange={e => setMinMb(Math.max(0, Number(e.target.value) || 0))} />
                <span>MB</span>
              </div>
              <p className="hint">{tr('最小体积只影响音视频。更改规则会重新计算所有未发送任务的勾选。', 'The size limit applies only to audio and video. Changing these rules resets selections for all unsent tasks.')}</p>
            </div>
          </details>
        )}

        {(resolved.length > 0 || incoming.length > 0) && (
          <section className="links-list">
            <div className="row">
              <h2 className="grow">{tr('任务列表', 'Tasks')}</h2>
              <Button size="sm" disabled={working} onClick={() => setConfirmDiscard(true)}>
                {tr('丢弃未发送项', 'Discard unsent tasks')}
              </Button>
              <Button size="sm" variant="primary" disabled={!readyCount || batching || discarding || bitcometDown}
                loading={batching} onClick={() => void sendBatch(resolved)}>{tr(`发送 ${readyCount} 项至 BitComet`, `Send ${counted(readyCount, 'task')} to BitComet`)}</Button>
            </div>
            {confirmDiscard && (
              <div className="note warn row" role="alert">
                <span className="grow">{tr(`将丢弃 ${resolved.length} 项未发送任务，已下载文件会保留。`, `Discard ${counted(resolved.length, 'unsent task')}? Downloaded files will be kept.`)}</span>
                <Button size="sm" variant="danger" disabled={working} onClick={() => void discard(resolved)}>{tr('确认丢弃', 'Confirm discard')}</Button>
                <Button size="sm" onClick={() => setConfirmDiscard(false)}>{tr('取消', 'Cancel')}</Button>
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
              const rowLabel = stage ? stageLabels[stage] : fetching ? tr('获取文件列表', 'Getting files')
                : !t.ready ? tr('解析失败', 'Could not load files') : failed ? tr('发送失败', 'Send failed')
                : selected.size > 0 ? tr('待发送', 'Ready to send') : tr('待选文件', 'Select files')
              return (
                <div key={t.infohash}>
                  <div className="links-row">
                    <button type="button" className="tor-toggle" disabled={!t.ready} aria-expanded={open}
                      aria-controls={open ? `tor-body-${t.infohash}` : undefined}
                      onClick={() => toggleExpanded(t.infohash)}>
                      <ToolIcon slug={sources.has(t.infohash) ? 'magnet-scraper' : 'torrent-downloader'} size={32} />
                      <span className="grow">
                        <strong title={name}>{truncateMiddle(name, 60)}</strong>
                        {t.ready && <small>{tr(`已选 ${selected.size} / ${t.files.length} 个文件`, `${selected.size} / ${t.files.length} selected`)} · {formatBytes(bytes)}</small>}
                      </span>
                      {t.ready && <Icon name="chevron" size={14} />}
                    </button>
                    <span className={`tor-state status-${rowStatus}`}><StatusIcon status={rowStatus} />{rowLabel}</span>
                    {t.ready && (
                      <Button size="sm" disabled={!selected.size || batching || discarding || bitcometDown}
                        onClick={() => void sendBatch([t])}>{failed ? tr('重新发送', 'Resend') : tr('发送此项', 'Send')}</Button>
                    )}
                    <Button size="sm" variant="ghost" disabled={batching || discarding}
                      onClick={() => void discard([t])}>{tr('丢弃', 'Discard')}</Button>
                  </div>
                  {open && t.ready && (
                    <fieldset className="tor-body" disabled={batching || discarding} id={`tor-body-${t.infohash}`}>
                      <div className="row">
                        <Button size="sm" variant="ghost" onClick={() => setAllFiles(t, true)}>{tr('全选', 'Select all')}</Button>
                        <Button size="sm" variant="ghost" onClick={() => setAllFiles(t, false)}>{tr('取消全选', 'Deselect all')}</Button>
                        {!selected.size && <span className="hint">{tr('至少勾选一个文件才能发送。', 'Select at least one file to send.')}</span>}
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
                  {item.queued ? tr('排队中', 'Queued') : tr('获取文件列表', 'Getting files')}
                </span>
              </div>
            ))}
          </section>
        )}

        {failures.length > 0 && (
          <section className="links-list">
            <div className="row">
              <h2 className="grow">{tr(`失败 · ${failures.length} 项`, `Failed · ${failures.length}`)}</h2>
              <Button size="sm" variant="ghost" onClick={() => setFailures([])}>{tr('清空失败记录', 'Clear failures')}</Button>
            </div>
            {failures.map((f, i) => (
              <div key={i} className="links-row">
                <strong>{truncateMiddle(f.id, 60)}</strong>
                <span>{describe(f.reason)}</span>
              </div>
            ))}
            {copyableFailures.length > 0 && (
              <div>
                <h2>{tr('失败的磁链', 'Failed magnet links')}</h2>
                <CodeBox text={copyableFailures.map(f => f.magnet).join('\n')} />
              </div>
            )}
          </section>
        )}
        {sent.length > 0 && (
          <section className="links-list">
            <h2>{tr(`已交给 BitComet · ${sent.length} 项`, `Sent to BitComet · ${sent.length}`)}</h2>
            {sent.map((receipt, i) => (
              <div className="links-row" key={i}>
                <StatusIcon status="done" />
                <strong className="grow">{receipt.name}</strong>
                <span>{receipt.device ?? thisMac} · {tr(`${receipt.files} 个文件`, counted(receipt.files, 'file'))}</span>
              </div>
            ))}
          </section>
        )}
      </div>
    </div>
  )
}
