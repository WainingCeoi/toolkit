import { useEffect, useState } from 'react'
import { counted, useI18n, type Translate } from '../i18n'
import { api, artifactUrl } from '../api'
import Button from '../components/Button'
import Icon from '../components/Icon'
import ProgressPanel, { type ProgressPanelProps } from '../components/ProgressPanel'
import ToolHeader from '../components/ToolHeader'
import ToolIcon from '../components/ToolIcon'
import { useToolActive, useToolActivity, useToolBusy } from '../toolHost'
import type { WebPdfCapture } from '../types/api'
import './documents.css'

type Operation = 'opening' | 'capturing' | 'closing'

function sessionProgress(
  operation: Operation | null,
  open: boolean,
  error: string | null,
  result: WebPdfCapture | null,
  t: Translate,
): ProgressPanelProps | null {
  if (operation === 'opening') {
    return {
      status: 'running', title: t('正在打开 Chrome', 'Opening Chrome'), step: 0,
      detail: t('载入后需要你在 Chrome 中滚动页面。', 'Once the page opens, scroll down in Chrome.'),
    }
  }
  if (operation === 'capturing') {
    return {
      status: 'running', title: t('正在采集图片并生成 PDF', 'Capturing images and creating the PDF'), step: 2,
      detail: t('请保持 Chrome 窗口开启，成功后会自动关闭。', 'Keep Chrome open. The window closes automatically when the PDF is ready.'),
    }
  }
  if (operation === 'closing') return { status: 'running', title: t('正在关闭 Chrome', 'Closing Chrome') }
  if (error) return { status: 'failed', title: t('本次操作未完成', 'Could not finish this step'), detail: error }
  if (open) {
    return {
      status: 'waiting',
      title: t('等你在 Chrome 滚到页底', 'Scroll to the bottom in Chrome'),
      detail: t('滚到页面最下方，等图片全部加载后，回到这里开始采集。', 'Scroll to the bottom, wait for all images to load, then return here to start capture.'),
      step: 1,
    }
  }
  if (!result) return null
  return {
    status: result.skipped || result.warn ? 'partial' : 'done',
    title: t(`PDF 已生成 · ${result.pages} 页`, `PDF ready · ${counted(result.pages, 'page')}`),
    detail: result.skipped
      ? t(`有 ${result.skipped} 张图片未能载入，已跳过。`, `Skipped ${counted(result.skipped, 'image')} that failed to load.`)
      : t('Chrome 窗口已关闭。', 'The Chrome window has closed.'),
  }
}

export default function WebImagesToPdf() {
  const { t, errorText } = useI18n()
  const [url, setUrl] = useState('')
  const [source, setSource] = useState('')
  const [open, setOpen] = useState(false)
  const [operation, setOperation] = useState<Operation | null>(null)
  const [result, setResult] = useState<WebPdfCapture | null>(null)
  const [error, setError] = useState<string | null>(null)
  const active = useToolActive()
  const progress = sessionProgress(operation, open, error && errorText(error), result, t)
  const idle = !open && !operation

  useToolBusy(!!operation)
  useToolActivity(progress?.status ?? null, progress?.title ?? '', result?.name || source || undefined)

  // Ignore stale status responses after opening, capturing or closing the shared window.
  useEffect(() => {
    if (!active || operation) return
    let alive = true
    const tick = async () => {
      try {
        const status = await api.webpdfStatus()
        if (!alive) return
        setOpen(status.open)
        if (!status.open) setSource('')
      } catch {
        // A transient connection failure does not mean the window was closed.
      }
    }
    void tick()
    const timer = setInterval(tick, 3000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [active, operation])

  async function run(action: Operation) {
    setError(null)
    setOperation(action)
    try {
      if (action === 'opening') {
        await api.webpdfOpen(url.trim())
        setSource(url.trim())
        setOpen(true)
      } else {
        if (action === 'capturing') setResult(await api.webpdfCapture())
        else await api.webpdfClose()
        setOpen(false)
        setSource('')
      }
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setOperation(null)
    }
  }

  return (
    <div className="documents">
      <ToolHeader slug="web-images-to-pdf" />
      {progress && (
        <ProgressPanel
          {...progress}
          steps={progress.step == null ? undefined : [t('打开网页', 'Open page'), t('加载图片', 'Load images'), t('生成 PDF', 'Create PDF')]}
          actions={idle && result && <Button size="sm" onClick={() => { setResult(null); setUrl('') }}>{t('新建任务', 'New task')}</Button>}
        />
      )}
      {idle && !result && (
        <form onSubmit={e => { e.preventDefault(); if (url.trim()) void run('opening') }}>
          <div className="field">
            <label htmlFor="wipdf-url">{t('网页地址', 'Page URL')}</label>
            <input
              id="wipdf-url"
              className="control"
              type="url"
              required
              placeholder="https://…"
              value={url}
              onChange={e => setUrl(e.target.value)}
            />
          </div>
          <p className="hint">
            {t('使用共享的 Chrome 窗口打开页面。加载完所有图片后，再回到这里采集并生成 PDF。',
              'The page opens in a shared Chrome window. Let all images load, then come back here to capture them as a PDF.')}
          </p>
          <Button type="submit" variant="primary" disabled={!url.trim()}>{t('在 Chrome 中打开', 'Open in Chrome')}</Button>
        </form>
      )}
      {open && !operation && (
        <div className="row">
          <Button variant="primary" onClick={() => run('capturing')}>{t('我已滚到底，开始采集', 'Capture images')}</Button>
          <Button onClick={() => run('closing')}>{t('关闭 Chrome', 'Close Chrome')}</Button>
        </div>
      )}
      {result && (
        <>
          <div className="doc-line">
            <ToolIcon slug="doc-to-pdf" size={32} />
            <span className="grow">{result.name}</span>
            <Button variant="primary" as="a" href={artifactUrl(result.artifact_id)}>
              <Icon name="download" size={16} /> {t('下载 PDF', 'Download PDF')}
            </Button>
          </div>
          {result.warn && <div className="note warn">{t('未能添加书签，', 'Could not add bookmarks. ')}{errorText(result.warn)}</div>}
        </>
      )}
      {(open || operation || result) && (
        <>
          <h2>{t('来源网页', 'Source page')}</h2>
          <div className="doc-line">
            <ToolIcon slug="web-images-to-pdf" size={32} />
            <span className="grow">{source || (open ? t('当前共享窗口', 'Current shared window') : url)}</span>
            <small>Google Chrome</small>
          </div>
        </>
      )}
      {open && !operation && (
        <p className="hint">
          {t('请检查 Chrome 中的页面是否正确。一次只能打开一个会话，其他调用者也会受到关闭操作的影响。',
            'Check the page in Chrome. Everyone shares one session, so closing it affects other users.')}
        </p>
      )}
    </div>
  )
}
