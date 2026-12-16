import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '../api'
import { useToolJob } from '../jobs'
import JobPanel from '../components/JobPanel'
import CodeBox from '../components/CodeBox'
import Button from '../components/Button'
import ToolHeader from '../components/ToolHeader'
import ProgressPanel from '../components/ProgressPanel'
import { useToolActivity, useToolBusy } from '../toolHost'
import { magnetProgress } from '../magnetProgress'
import './links.css'
import Icon from '../components/Icon'
import type { DedupeResult, MagnetConfig, MagnetResult } from '../types/api'

const MODES = [
  { key: 'auto', label: '自动采集' },
  { key: 'manual', label: '手动采集' },
  { key: 'cleanup', label: '文本去重' },
] as const

type MagnetMode = (typeof MODES)[number]['key']

interface MagnetDraft {
  website_url: string
  cutoff_video: string
  dirty: boolean
}

function configDraft(config: MagnetConfig | null): MagnetDraft {
  return {
    website_url: config?.website_url ?? '',
    cutoff_video: config?.cutoff_video ?? '',
    dirty: false,
  }
}

function splitLines(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((line: string) => line.trim())
    .filter(Boolean)
}

export default function MagnetScraper() {
  const [mode, setMode] = useState<MagnetMode>('auto')

  const [startPage, setStartPage] = useState('1')
  const [config, setConfig] = useState<MagnetConfig | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)
  const [configLoading, setConfigLoading] = useState(true)
  const [configReload, setConfigReload] = useState(0)
  const configRequest = useRef(0)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [draft, setDraft] = useState<MagnetDraft>(() => configDraft(null))
  const [saving, setSaving] = useState(false)
  const [settingsError, setSettingsError] = useState<string | null>(null)
  const [settingsSaved, setSettingsSaved] = useState(false)

  const [manualRaw, setManualRaw] = useState('')

  const [dedupeRaw, setDedupeRaw] = useState('')
  const [dedupeResult, setDedupeResult] = useState<DedupeResult | null>(null)
  const [dedupeError, setDedupeError] = useState<string | null>(null)
  const [dedupeBusy, setDedupeBusy] = useState(false)

  const { start, snapshot, running, error, setError, newTask } = useToolJob<MagnetResult>('/tools/magnet-scraper')
  const finishedJobId = snapshot && snapshot.state !== 'running' ? snapshot.id : null

  useEffect(() => {
    let active = true
    const requestId = ++configRequest.current
    api
      .magnetConfig()
      .then((next) => {
        if (!active || requestId !== configRequest.current) return
        setConfig(next)
        setConfigError(null)
        // Automatic runs advance the cutoff; leave any unsaved edits intact.
        setDraft((current) => current.dirty ? current : configDraft(next))
      })
      .catch((e: Error) => {
        if (active && requestId === configRequest.current) setConfigError(e.message)
      })
      .finally(() => {
        if (active && requestId === configRequest.current) setConfigLoading(false)
      })
    return () => { active = false }
  }, [finishedJobId, configReload])

  function closeSettings() {
    setSettingsOpen(false)
    setDraft(configDraft(config))
    setSettingsError(null)
    setSettingsSaved(false)
  }

  function toggleSettings() {
    if (settingsOpen) {
      closeSettings()
      return
    }
    setDraft(configDraft(config))
    setSettingsError(null)
    setSettingsSaved(false)
    setSettingsOpen(true)
  }

  function editSetting(key: 'website_url' | 'cutoff_video', value: string) {
    setDraft((current) => ({ ...current, [key]: value, dirty: true }))
    setSettingsError(null)
    setSettingsSaved(false)
  }

  async function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    // A delayed GET must not replace the settings returned by this save.
    ++configRequest.current
    setConfigLoading(false)
    setSaving(true)
    setSettingsError(null)
    setSettingsSaved(false)
    try {
      const next = await api.magnetSaveConfig({
        website_url: draft.website_url.trim(),
        cutoff_video: draft.cutoff_video.trim(),
      })
      // A run may finish and start another GET while the PUT is in flight.
      ++configRequest.current
      setConfigLoading(false)
      setConfig(next)
      setConfigError(null)
      setDraft(configDraft(next))
      setSettingsSaved(true)
    } catch (e) {
      setSettingsError((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  function retryConfig() {
    setConfigError(null)
    setConfigLoading(true)
    setConfigReload((value) => value + 1)
  }

  function startAuto() {
    const page = Number(startPage)
    if (!Number.isInteger(page) || page < 1) {
      setError('起始页必须是大于等于 1 的整数。')
      return
    }
    start(() => api.magnetAuto(page))
  }

  function startManual() {
    start(() => api.magnetManual(splitLines(manualRaw)))
  }

  async function runDedupe() {
    setDedupeResult(null)
    setDedupeBusy(true)
    setDedupeError(null)
    try {
      setDedupeResult(await api.magnetDedupe(splitLines(dedupeRaw)))
    } catch (e) {
      setDedupeResult(null)
      setDedupeError((e as Error).message)
    } finally {
      setDedupeBusy(false)
    }
  }

  const missingConfig = config && (!config.website_url_set || !config.cutoff_set)
  const autoReady = config && !missingConfig && !configError && !configLoading

  const displayJob = snapshot && (!running || snapshot.state === 'running')
  const currentMode = displayJob && snapshot.progress
    ? snapshot.progress.phase === 'manual' ? 'manual' : 'auto'
    : mode
  const cleanup = currentMode === 'cleanup'
  const dedupeStatus = dedupeBusy ? 'running' : dedupeError ? 'failed' : dedupeResult ? 'done' : null
  const dedupeTitle = dedupeBusy ? '正在去除重复磁链' : dedupeResult ? `保留 ${dedupeResult.count} 条磁链` : '去重失败'
  const inputCount = dedupeResult ? splitLines(dedupeRaw).length : 0
  useToolActivity(cleanup ? dedupeStatus : null, dedupeTitle, '文本去重')
  useToolBusy(saving || dedupeBusy)

  const results = displayJob ? snapshot.result : null
  const manual = currentMode === 'manual'

  function showFailedUrls(urls: string[]) {
    newTask()
    setMode('manual')
    setManualRaw(urls.join('\n'))
  }

  return (
    <div>
      <ToolHeader slug="magnet-scraper" />
      <div className="links-stack">
        <div className="row">
          {displayJob ? (
            <h2>{manual ? '手动采集' : '自动采集'}</h2>
          ) : (
            <div className="links-modes" role="group" aria-label="采集方式">
              {MODES.map(m => (
                <button type="button" key={m.key} aria-pressed={currentMode === m.key}
                  disabled={running || dedupeBusy} onClick={() => { setError(null); setMode(m.key) }}>
                  {m.label}
                </button>
              ))}
            </div>
          )}
          <div className="grow" />
          <Button aria-expanded={settingsOpen} aria-controls="magnet-settings"
            disabled={saving} onClick={toggleSettings}>
            <Icon name="settings" size={16} /> 采集设置
          </Button>
        </div>

        {configError && (
          <div className="note warn" role="alert">
            无法读取采集设置 · {configError}
            <Button size="sm" onClick={retryConfig} loading={configLoading}>重新载入</Button>
          </div>
        )}
        {settingsOpen && (
          <div id="magnet-settings" className="links-settings">
            {config ? (
              <form aria-label="采集设置" onSubmit={saveSettings}>
                <div className="field">
                  <label htmlFor="magnet-website">源站网址</label>
                  <input id="magnet-website" type="url" className="control"
                    placeholder="https://example.com" value={draft.website_url}
                    onChange={e => editSetting('website_url', e.target.value)}
                    disabled={saving} autoComplete="off" spellCheck={false} aria-describedby="magnet-website-hint" />
                  <p id="magnet-website-hint" className="hint">填写网站根地址，去掉末尾的 /page/1/。</p>
                </div>
                <div className="field">
                  <label htmlFor="magnet-cutoff">上次观看的视频网址</label>
                  <input id="magnet-cutoff" type="url" className="control"
                    placeholder="https://example.com/last-watched-video" value={draft.cutoff_video}
                    onChange={e => editSetting('cutoff_video', e.target.value)}
                    disabled={saving} autoComplete="off" spellCheck={false} aria-describedby="magnet-cutoff-hint" />
                  <p id="magnet-cutoff-hint" className="hint">自动采集会在这里停止翻页。成功采集后，会更新此位置。</p>
                </div>
                {settingsError && <div className="note error" role="alert">{settingsError}</div>}
                {settingsSaved && <div className="note ok" role="status">已保存，下次自动采集时生效。</div>}
                <div className="row">
                  <Button type="submit" variant="primary" loading={saving} disabled={!draft.dirty}>保存设置</Button>
                  <Button onClick={closeSettings} disabled={saving}>{settingsSaved ? '完成' : '取消'}</Button>
                  {draft.dirty && <span className="hint">保存后才能开始自动采集。</span>}
                </div>
              </form>
            ) : (
              <div role="status">{configLoading ? '正在读取设置…' : '请重新载入设置。'}</div>
            )}
          </div>
        )}

        {cleanup ? (
          <>
            {dedupeStatus && (
              <ProgressPanel title={dedupeTitle} status={dedupeStatus}
                detail={dedupeError || (dedupeResult
                  ? `输入 ${inputCount} 条，移除 ${inputCount - dedupeResult.count} 条重复磁链。`
                  : '保留首次出现的磁链。')} />
            )}
            {dedupeResult ? (
              <section>
                <div className="row">
                  <h2 className="grow">去重后的磁链</h2>
                  <Button size="sm" onClick={() => setDedupeResult(null)}>编辑输入</Button>
                </div>
                <CodeBox text={dedupeResult.unique.join('\n')} />
              </section>
            ) : (
              <div>
                <div className="field">
                  <label htmlFor="magnet-dedupe-links">待去重磁链 · 每行一条</label>
                  <textarea id="magnet-dedupe-links" className="control" rows={8} value={dedupeRaw}
                    onChange={e => setDedupeRaw(e.target.value)} disabled={dedupeBusy}
                    placeholder={'magnet:?xt=…\nmagnet:?xt=…'} />
                </div>
                <Button variant="primary" loading={dedupeBusy} disabled={!dedupeRaw.trim()} onClick={runDedupe}>
                  开始去重
                </Button>
              </div>
            )}
          </>
        ) : (
          <>
            {error && <div className="note error" role="alert">{error}</div>}
            {displayJob ? (
              <JobPanel snapshot={snapshot} {...magnetProgress(snapshot)}
                stopHint="本轮采集会中断，上次观看记录保持不变。"
                actions={!running && <Button size="sm" onClick={() => { setMode(currentMode); newTask() }}>新建任务</Button>}>
                {results && results.cutoff_found === false && results.error &&
                  <div className="note error">{results.error}</div>}
                {results && results.cutoff_found !== false && (
                  <>
                    {results.failed.length > 0 && (
                      <section className="links-list">
                        <div className="row">
                          <h2 className="grow">采集失败</h2>
                          <Button size="sm" onClick={() => showFailedUrls(results.failed.map(f => f.url))}>
                            用失败网址新建任务
                          </Button>
                        </div>
                        <CodeBox text={results.failed.map(f => f.url).join('\n')} />
                        <details className="expander">
                          <summary>失败原因</summary>
                          <div className="body">
                            {results.failed.map((f, i) => (
                              <div className="links-row" key={i}>
                                <span className="grow">{f.url}</span>
                                <span>{f.reason === 'no magnet link on page' ? '页面没有磁链' : f.reason}</span>
                              </div>
                            ))}
                          </div>
                        </details>
                      </section>
                    )}
                    {results.successful.length > 0 && (
                      <section className="links-list">
                        <h2>去重后的磁链</h2>
                        <CodeBox text={results.successful.map(s => s.result).join('\n')} />
                      </section>
                    )}
                  </>
                )}
              </JobPanel>
            ) : running ? (
              <ProgressPanel status="running" title="正在提交采集任务" />
            ) : manual ? (
              <div>
                <div className="field">
                  <label htmlFor="magnet-manual-urls">视频页网址 · 每行一条</label>
                  <textarea id="magnet-manual-urls" className="control" rows={8} value={manualRaw}
                    onChange={e => setManualRaw(e.target.value)} placeholder={'https://…\nhttps://…'} />
                  <p className="hint">手动采集不会更改上次观看的位置。</p>
                </div>
                <Button variant="primary" disabled={!manualRaw.trim()} onClick={startManual}>开始采集</Button>
              </div>
            ) : (
              <div>
                {config && (
                  <div className="links-list">
                    <div className="links-row"><span>源站</span><strong>{config.website_url || '未设置'}</strong></div>
                    <div className="links-row"><span>上次观看</span><strong>{config.cutoff_video || '未设置'}</strong></div>
                  </div>
                )}
                {configLoading && <p className="hint" role="status">正在读取设置…</p>}
                {missingConfig && <p className="note warn">请先在采集设置中填写源站和上次观看的视频网址。</p>}
                <div className="field">
                  <label htmlFor="magnet-start-page">起始页</label>
                  <input id="magnet-start-page" type="number" min={1} step={1}
                    className="control links-number" value={startPage} onChange={e => setStartPage(e.target.value)} />
                  <p className="hint">从起始页向后查找，最多 100 页。找不到上次观看的位置时，不采集或更新记录。</p>
                </div>
                <Button variant="primary" disabled={saving || !autoReady || (settingsOpen && draft.dirty)}
                  onClick={startAuto}>开始采集</Button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
