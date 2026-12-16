import { useEffect, useState } from 'react'
import { ApiError, api } from '../api'
import { counted, useI18n } from '../i18n'
import { useToolJob } from '../jobs'
import { useToolActivity, useToolBusy } from '../toolHost'
import { fileProgress, purgeSteps } from '../fileProgress'
import { formatBytes } from '../formatBytes'
import FolderField from '../components/FolderField'
import JobPanel from '../components/JobPanel'
import ProgressPanel from '../components/ProgressPanel'
import Button from '../components/Button'
import ToolHeader from '../components/ToolHeader'
import { FileErrors, FileList } from '../components/FileReport'
import type { PurgeResult, PurgeScanResult } from '../types/api'

type ScanState = PurgeScanResult & { folder: string; patterns: string }

const SCAN_LIFETIME = 30 * 60 * 1000
const DEFAULT_PATTERNS = '*.dwl *.dwl2 *.bak *.log *.db *.tmp *.err'

// Mirrors the backend's normalize_pattern; keep them in sync.
const GLOB_CHARS = /[*?[\]{}]/
// Whole bracket expression: it matches one arbitrary char, so `*[!/]*` is a catch-all.
const BRACKET = /\[!?\]?[^\]]*\]/g
const EDGES = /^[*?.{},]+|[*?.{},]+$/g

function normalizeToken(raw: string): string | null {
  const token = raw.trim()
  if (!token) return null
  if (!GLOB_CHARS.test(token)) return `*.${token.replace(/^\.+/, '')}`
  return token.replace(BRACKET, '').replace(EDGES, '') ? token : null
}

function livePatterns(raw: string): string[] {
  const patterns = new Set<string>()
  for (const token of raw.replace(/,/g, ' ').split(/\s+/)) {
    if (!token) continue
    const pattern = normalizeToken(token)
    if (pattern) patterns.add(pattern)
  }
  return [...patterns].sort()
}

export default function CachePurge() {
  const { t, errorText } = useI18n()
  const [folder, setFolder] = useState('~/Desktop')
  const [patternsRaw, setPatternsRaw] = useState(DEFAULT_PATTERNS)
  const [scan, setScan] = useState<ScanState | null>(null)
  const [scanning, setScanning] = useState(false)
  const [scanError, setScanError] = useState<Error | 'expired' | null>(null)
  const [confirm, setConfirm] = useState(false)
  const { start, snapshot, running, error, setError, newTask } = useToolJob<PurgeResult>('/tools/cache-purge')

  const matching = livePatterns(patternsRaw)
  const current = scan && scan.folder === folder && scan.patterns === patternsRaw ? scan : null
  const count = current?.files.length ?? 0
  const review = current && count > 0
  const title = scanning ? t('正在扫描缓存', 'Scanning for cache files') : scanError ? t('需要重新扫描', 'Scan again')
    : review ? t(`待核对 · ${count} 个文件，共 ${formatBytes(current.total_bytes)}`, `Review ${counted(count, 'file')} · ${formatBytes(current.total_bytes)}`)
    : t('没有找到匹配文件', 'No matching files found')
  const detail = scanError === 'expired'
    ? t('清单已过期或已使用，请重新扫描并核对最新路径。', 'This list expired or was already used. Scan again and review the new paths.')
    : scanError ? errorText(scanError.message)
    : scanning ? t('正在匹配文件，核对清单前不会删除任何内容。', 'Looking for matches. Nothing will be deleted until you confirm.')
    : review ? t('确认后将永久删除清单中的全部文件，无法从废纸篓恢复。', 'Confirming permanently deletes every file on the list. You cannot recover them from the Trash.')
    : t('没有删除任何文件。', 'No files were deleted.')
  const status = scanning ? 'running' : scanError ? 'failed' : review ? 'waiting'
    : current ? (current.errors.length ? 'partial' : 'done') : null
  useToolBusy(scanning)
  useToolActivity(!snapshot && !running ? status : null, title, folder)

  function expire() {
    setScan(null)
    setConfirm(false)
    setScanError('expired')
  }

  // The server still enforces expiry and single use if the browser suspends this timer.
  useEffect(() => {
    if (!scan) return
    const timer = window.setTimeout(expire, SCAN_LIFETIME)
    return () => window.clearTimeout(timer)
  }, [scan])

  async function runScan() {
    setScanning(true)
    setScan(null)
    setScanError(null)
    setConfirm(false)
    setError(null)
    try {
      const result = await api.purgeScan(folder, patternsRaw)
      setScan({ ...result, folder, patterns: patternsRaw })
    } catch (err) {
      setScanError(err as Error)
    } finally {
      setScanning(false)
    }
  }

  async function runDelete() {
    if (!current || !count || !confirm || scanning || running) return
    setConfirm(false)
    let stale = false
    const id = await start(async () => {
      try {
        return await api.purgeDelete(current.scan_id)
      } catch (err) {
        stale = err instanceof ApiError && err.status === 409
        throw err
      }
    })
    if (id) setScan(null)
    if (stale) {
      setError(null)
      expire()
    }
  }

  const result = snapshot?.result
  const setup = (
    <>
      <div className="file-pair">
        <FolderField
          label={t('扫描目录', 'Folder to scan')} value={folder} startDir={folder}
          onChange={value => { setFolder(value); setConfirm(false) }}
          placeholder="~/Library/Caches"
        />
        <div className="field">
          <label htmlFor="purge-patterns">{t('扩展名或匹配规则', 'Extensions or patterns')}</label>
          <input
            id="purge-patterns"
            className="control"
            value={patternsRaw}
            onChange={event => { setPatternsRaw(event.target.value); setConfirm(false) }}
            placeholder={DEFAULT_PATTERNS}
            spellCheck={false}
          />
          <p className="hint">{t('用空格或逗号分隔，tmp 会匹配 *.tmp。', 'Separate entries with spaces or commas. Enter tmp to match *.tmp.')}</p>
        </div>
      </div>
      {matching.length > 0
        ? <p className="file-message">{t(`${matching.length} 条规则`, counted(matching.length, 'pattern'))} · <code>{matching.join(', ')}</code></p>
        : <p className="file-message">{t('请至少输入一条具体规则。匹配全部文件的规则会被忽略。', 'Enter at least one specific pattern. Toolkit ignores patterns that match every file.')}</p>}
      {scan && !current && <p className="note warn">{t('目录或规则已更改，请重新扫描。', 'The folder or patterns changed. Scan again.')}</p>}
      <div className="row">
        <Button variant={review ? 'secondary' : 'primary'} onClick={runScan} disabled={!folder.trim() || !matching.length}>
          {scan || scanError ? t('重新扫描缓存', 'Scan again') : t('扫描缓存', 'Scan for cache files')}
        </Button>
        <span className="hint">{t('扫描只生成清单。删除前需要确认所有匹配文件。', 'Scanning creates a list. Review all matches before deleting.')}</span>
      </div>
    </>
  )

  return (
    <div>
      <ToolHeader slug="cache-purge" />
      <div className="file-workspace">
        {snapshot ? (
          <JobPanel
            snapshot={snapshot}
            {...fileProgress(snapshot, t)}
            stopHint={t('当前批次可能会继续删除文件。已删除的文件无法恢复，再次清理前需要重新扫描。',
              'The current batch may still delete files. You cannot undo deletions. Scan again before the next cleanup.')}
            actions={!running && <Button size="sm" onClick={newTask}>{t('新建任务', 'New task')}</Button>}
          >
            {result && <>
              <FileErrors title={t('删除失败', 'Failed deletions')} items={result.failed} />
              {result.deleted.length > 0 && <FileList title={t('已删除文件', 'Deleted files')} paths={result.deleted} />}
            </>}
          </JobPanel>
        ) : running ? (
          <ProgressPanel title={t('正在提交清理任务', 'Starting cleanup')} status="running" steps={purgeSteps(t)} step={2} />
        ) : (
          <>
            {status && (
              <ProgressPanel
                title={title}
                status={status}
                steps={scanning || review ? purgeSteps(t) : undefined}
                step={scanning ? 0 : 1}
                detail={detail}
              />
            )}
            {current && <>
              {current.rejected_tokens.length > 0 && (
                <div className="note warn">{t('已忽略范围过大的规则', 'Ignored overly broad patterns')} · {current.rejected_tokens.join(', ')}</div>
              )}
              <FileErrors title={t('未能扫描的位置', 'Locations that could not be scanned')} items={current.errors} />
              {review && <>
                <FileList key={current.scan_id} title={t('待删除清单', 'Files to delete')} paths={current.files} />
                <label className="check">
                  <input type="checkbox" checked={confirm} onChange={event => setConfirm(event.target.checked)} />
                  {t(`我已核对以上 ${count} 个路径，确认永久删除清单中的所有文件。`,
                    `I reviewed ${counted(count, 'path')} and confirm permanent deletion of every file on this list.`)}
                </label>
                <div className="row">
                  <Button variant="danger" onClick={runDelete} disabled={!confirm}>
                    {t(`永久删除 ${count} 个文件`, `Permanently delete ${counted(count, 'file')}`)}
                  </Button>
                  <span className="file-message">{t('清单有效期为 30 分钟，修改规则后需要重新扫描。', 'The list expires in 30 minutes. Scan again if you change the patterns.')}</span>
                </div>
              </>}
            </>}
            {!scanning && setup}
          </>
        )}
        {error && <div className="note error" role="alert">{errorText(error)}</div>}
      </div>
    </div>
  )
}
