import { useEffect, useRef, useState, type FormEvent } from 'react'
import { counted, useI18n } from '../i18n'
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

const MODES = ['auto', 'manual', 'cleanup'] as const
type MagnetMode = (typeof MODES)[number]

const magnetErrors = new Map([
  ['Source website must be a valid http:// or https:// URL.', '请填写有效的 http:// 或 https:// 源站网址。'],
  ['Last watched video URL must be a valid http:// or https:// URL.', '请填写有效的 http:// 或 https:// 视频网址。'],
  ['Could not read magnet settings from backend/.env.', '无法从 backend/.env 读取采集设置。'],
  ['Could not save magnet settings. Check that backend/.env is writable.', '无法保存采集设置，请确认 backend/.env 可写。'],
  ['Please enter at least one URL', '请填写至少一个网址。'],
  ['Please enter at least one magnet link', '请填写至少一条磁链。'],
  ['no magnet link on page', '页面没有磁链'],
])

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
  const { t, language, errorText } = useI18n()
  const describeError = (message: string) => {
    if (language === 'en') return message
    return magnetErrors.get(message) ?? errorText(message).replace(/^(?:❌\s*)?Error on page (\d+): /, '第 $1 页读取失败 · ')
  }
  const labels = {
    auto: t('自动采集', 'Automatic'),
    manual: t('手动采集', 'Manual'),
    cleanup: t('文本去重', 'Remove duplicates'),
  }
  const [invalidPage, setInvalidPage] = useState(false)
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
      setInvalidPage(true)
      return
    }
    setInvalidPage(false)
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
  const dedupeTitle = dedupeBusy ? t('正在去除重复磁链', 'Removing duplicate links')
    : dedupeResult ? t(`保留 ${dedupeResult.count} 条磁链`, `Kept ${counted(dedupeResult.count, 'magnet link')}`)
    : t('去重失败', 'Could not remove duplicates')
  const inputCount = dedupeResult ? splitLines(dedupeRaw).length : 0
  useToolActivity(cleanup ? dedupeStatus : null, dedupeTitle, labels.cleanup)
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
            <h2>{labels[currentMode]}</h2>
          ) : (
            <div className="links-modes" role="group" aria-label={t('采集方式', 'Collection mode')}>
              {MODES.map(key => (
                <button type="button" key={key} aria-pressed={currentMode === key}
                  disabled={running || dedupeBusy} onClick={() => { setError(null); setInvalidPage(false); setMode(key) }}>
                  {labels[key]}
                </button>
              ))}
            </div>
          )}
          <div className="grow" />
          <Button aria-expanded={settingsOpen} aria-controls="magnet-settings"
            disabled={saving} onClick={toggleSettings}>
            <Icon name="settings" size={16} /> {t('采集设置', 'Collection settings')}
          </Button>
        </div>

        {configError && (
          <div className="note warn" role="alert">
            {t('无法读取采集设置', 'Could not load settings')} · {describeError(configError)}
            <Button size="sm" onClick={retryConfig} loading={configLoading}>{t('重新载入', 'Reload')}</Button>
          </div>
        )}
        {settingsOpen && (
          <div id="magnet-settings" className="links-settings">
            {config ? (
              <form aria-label={t('采集设置', 'Collection settings')} onSubmit={saveSettings}>
                <div className="field">
                  <label htmlFor="magnet-website">{t('源站网址', 'Source website')}</label>
                  <input id="magnet-website" type="url" className="control"
                    placeholder="https://example.com" value={draft.website_url}
                    onChange={e => editSetting('website_url', e.target.value)}
                    disabled={saving} autoComplete="off" spellCheck={false} aria-describedby="magnet-website-hint" />
                  <p id="magnet-website-hint" className="hint">{t('填写网站根地址，去掉末尾的 /page/1/。', 'Enter the root URL without the trailing /page/1/.')}</p>
                </div>
                <div className="field">
                  <label htmlFor="magnet-cutoff">{t('上次观看的视频网址', 'Last watched video URL')}</label>
                  <input id="magnet-cutoff" type="url" className="control"
                    placeholder="https://example.com/last-watched-video" value={draft.cutoff_video}
                    onChange={e => editSetting('cutoff_video', e.target.value)}
                    disabled={saving} autoComplete="off" spellCheck={false} aria-describedby="magnet-cutoff-hint" />
                  <p id="magnet-cutoff-hint" className="hint">{t('自动采集会在这里停止翻页。成功采集后，会更新此位置。', 'Automatic collection stops at this video and updates the URL after a successful run.')}</p>
                </div>
                {settingsError && <div className="note error" role="alert">{describeError(settingsError)}</div>}
                {settingsSaved && <div className="note ok" role="status">{t('已保存，下次自动采集时生效。', 'Saved for the next automatic run.')}</div>}
                <div className="row">
                  <Button type="submit" variant="primary" loading={saving} disabled={!draft.dirty}>{t('保存设置', 'Save settings')}</Button>
                  <Button onClick={closeSettings} disabled={saving}>{settingsSaved ? t('完成', 'Done') : t('取消', 'Cancel')}</Button>
                  {draft.dirty && <span className="hint">{t('保存后才能开始自动采集。', 'Save your changes before starting automatic collection.')}</span>}
                </div>
              </form>
            ) : (
              <div role="status">{configLoading ? t('正在读取设置…', 'Loading settings…') : t('请重新载入设置。', 'Please reload the settings.')}</div>
            )}
          </div>
        )}

        {cleanup ? (
          <>
            {dedupeStatus && (
              <ProgressPanel title={dedupeTitle} status={dedupeStatus}
                detail={dedupeError ? describeError(dedupeError) : (dedupeResult
                  ? t(`输入 ${inputCount} 条，移除 ${inputCount - dedupeResult.count} 条重复磁链。`,
                    `Removed ${counted(inputCount - dedupeResult.count, 'duplicate')} from ${counted(inputCount, 'link')}.`)
                  : t('保留首次出现的磁链。', 'Keeping the first occurrence of each link.'))} />
            )}
            {dedupeResult ? (
              <section>
                <div className="row">
                  <h2 className="grow">{t('去重后的磁链', 'Unique magnet links')}</h2>
                  <Button size="sm" onClick={() => setDedupeResult(null)}>{t('编辑输入', 'Edit input')}</Button>
                </div>
                <CodeBox text={dedupeResult.unique.join('\n')} />
              </section>
            ) : (
              <div>
                <div className="field">
                  <label htmlFor="magnet-dedupe-links">{t('待去重磁链 · 每行一条', 'Magnet links · One per line')}</label>
                  <textarea id="magnet-dedupe-links" className="control" rows={8} value={dedupeRaw}
                    onChange={e => setDedupeRaw(e.target.value)} disabled={dedupeBusy}
                    placeholder={'magnet:?xt=…\nmagnet:?xt=…'} />
                </div>
                <Button variant="primary" loading={dedupeBusy} disabled={!dedupeRaw.trim()} onClick={runDedupe}>
                  {t('开始去重', 'Remove duplicates')}
                </Button>
              </div>
            )}
          </>
        ) : (
          <>
            {invalidPage && <div className="note error" role="alert">{t('起始页必须是大于等于 1 的整数。', 'Enter a whole number of 1 or higher for the start page.')}</div>}
            {error && <div className="note error" role="alert">{describeError(error)}</div>}
            {displayJob ? (
              <JobPanel snapshot={snapshot} {...magnetProgress(snapshot, t)}
                stopHint={t('本轮采集会中断，上次观看记录保持不变。', 'This stops the current run and leaves your last watched video unchanged.')}
                actions={!running && <Button size="sm" onClick={() => { setMode(currentMode); newTask() }}>{t('新建任务', 'New task')}</Button>}>
                {results && results.cutoff_found === false && results.error &&
                  <div className="note error">{describeError(results.error)}</div>}
                {results && results.cutoff_found !== false && (
                  <>
                    {results.failed.length > 0 && (
                      <section className="links-list">
                        <div className="row">
                          <h2 className="grow">{t('采集失败', 'Failed pages')}</h2>
                          <Button size="sm" onClick={() => showFailedUrls(results.failed.map(f => f.url))}>
                            {t('用失败网址新建任务', 'Retry failed URLs in a new task')}
                          </Button>
                        </div>
                        <CodeBox text={results.failed.map(f => f.url).join('\n')} />
                        <details className="expander">
                          <summary>{t('失败原因', 'Failure details')}</summary>
                          <div className="body">
                            {results.failed.map((f, i) => (
                              <div className="links-row" key={i}>
                                <span className="grow">{f.url}</span>
                                <span>{describeError(f.reason)}</span>
                              </div>
                            ))}
                          </div>
                        </details>
                      </section>
                    )}
                    {results.successful.length > 0 && (
                      <section className="links-list">
                        <h2>{t('去重后的磁链', 'Unique magnet links')}</h2>
                        <CodeBox text={results.successful.map(s => s.result).join('\n')} />
                      </section>
                    )}
                  </>
                )}
              </JobPanel>
            ) : running ? (
              <ProgressPanel status="running" title={t('正在提交采集任务', 'Submitting collection task')} />
            ) : manual ? (
              <div>
                <div className="field">
                  <label htmlFor="magnet-manual-urls">{t('视频页网址 · 每行一条', 'Video page URLs · One per line')}</label>
                  <textarea id="magnet-manual-urls" className="control" rows={8} value={manualRaw}
                    onChange={e => setManualRaw(e.target.value)} placeholder={'https://…\nhttps://…'} />
                  <p className="hint">{t('手动采集不会更改上次观看的位置。', 'Manual collection leaves your last watched video unchanged.')}</p>
                </div>
                <Button variant="primary" disabled={!manualRaw.trim()} onClick={startManual}>{t('开始采集', 'Start collection')}</Button>
              </div>
            ) : (
              <div>
                {config && (
                  <div className="links-list">
                    <div className="links-row"><span>{t('源站', 'Source website')}</span><strong>{config.website_url || t('未设置', 'Not set')}</strong></div>
                    <div className="links-row"><span>{t('上次观看', 'Last watched video')}</span><strong>{config.cutoff_video || t('未设置', 'Not set')}</strong></div>
                  </div>
                )}
                {configLoading && <p className="hint" role="status">{t('正在读取设置…', 'Loading settings…')}</p>}
                {missingConfig && <p className="note warn">{t('请先在采集设置中填写源站和上次观看的视频网址。', 'Add the source website and last watched video URL in collection settings first.')}</p>}
                <div className="field">
                  <label htmlFor="magnet-start-page">{t('起始页', 'Start page')}</label>
                  <input id="magnet-start-page" type="number" min={1} step={1}
                    className="control links-number" value={startPage} onChange={e => { setInvalidPage(false); setStartPage(e.target.value) }} />
                  <p className="hint">{t('从起始页向后查找，最多 100 页。找不到上次观看的位置时，不采集或更新记录。', 'Search up to 100 pages from this page. If the last watched video cannot be found, collection stops and the URL stays unchanged.')}</p>
                </div>
                <Button variant="primary" disabled={saving || !autoReady || (settingsOpen && draft.dirty)}
                  onClick={startAuto}>{t('开始采集', 'Start collection')}</Button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
