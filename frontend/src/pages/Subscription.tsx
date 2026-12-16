import { useEffect, useState } from 'react'
import { api, saveBlob } from '../api'
import Button from '../components/Button'
import CodeBox from '../components/CodeBox'
import ToolHeader from '../components/ToolHeader'
import ProgressPanel from '../components/ProgressPanel'
import ToolIcon from '../components/ToolIcon'
import Icon from '../components/Icon'
import { useToolActivity, useToolBusy } from '../toolHost'
import type { Subscription as SubscriptionData, SubsHistoryItem } from '../types/api'
import './links.css'

const formats = [
  { label: 'Raw', target: 'raw', ext: '.txt' },
  { label: 'Clash', target: 'clash', ext: '.yaml' },
  { label: 'Surge', target: 'surge', ext: '.conf' },
]
const linkNames: Record<string, string> = {
  auto: '自动', 'raw (Shadowrocket / V2rayN)': 'Raw', clash: 'Clash', surge: 'Surge',
}

function historyDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', {
    year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  })
}

function SubscriptionResult({ result, disabled, onExport }: {
  result: SubscriptionData
  disabled: boolean
  onExport: (target: string) => void
}) {
  const [selected, setSelected] = useState(0)
  const [expanded, setExpanded] = useState(false)
  const urls = Object.entries(result.urls)
  const link = urls[selected]
  const preview = expanded ? result.preview : result.preview.slice(0, 4)
  return (
    <>
      {result.warnings.length > 0 && (
        <div className="note warn" style={{ whiteSpace: 'pre-line' }}>{result.warnings.join('\n')}</div>
      )}
      <div>
        <div className="row">
          <h2 className="grow">订阅链接</h2>
          <div className="links-modes" role="group" aria-label="链接格式">
            {urls.map(([label], i) => (
              <button key={label} type="button" aria-pressed={i === selected} onClick={() => setSelected(i)}>
                {linkNames[label] ?? label}
              </button>
            ))}
          </div>
        </div>
        {link && <CodeBox key={link[0]} text={link[1]} />}
        <p className="hint">链接和二维码可用于导入配置，可能包含访问令牌，请勿公开。</p>
        <details className="expander">
          <summary>显示订阅二维码 · Raw / Shadowrocket</summary>
          <div className="body">
            <img src={api.subsQrUrl(result.sub_id)} width={200} alt="Raw 订阅二维码" />
          </div>
        </details>
        <div className="row">
          {formats.map(({ target, label, ext }) => (
            <Button key={target} disabled={disabled} onClick={() => onExport(target)}>
              <Icon name="download" size={15} /> 导出 {label} {ext}
            </Button>
          ))}
        </div>
      </div>
      <div className="links-list">
        <div className="row">
          <h2 className="grow">节点预览</h2>
          <span className="hint">显示 {preview.length} / {result.counts.output_nodes}</span>
          {result.preview.length > 4 && (
            <Button size="sm" variant="ghost" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
              {expanded ? '收起' : `展开 ${result.preview.length} 个预览`}
            </Button>
          )}
        </div>
        {preview.map((node, i) => (
          <details className="node-preview" key={i}>
            <summary className="links-row">
              <ToolIcon slug="subscription" size={31} />
              <strong className="grow">{String(node.name ?? '未命名节点')}</strong>
              <span>{String(node.server)}:{String(node.port)}</span>
              <Icon name="chevron" size={15} />
            </summary>
            <div className="row">
              <span>{String(node.type ?? '')} · {String(node.network ?? '')}</span>
              <span>Host · {String(node.host || '无')}</span>
              <span>SNI · {String(node.sni || '无')}</span>
              <span>TLS · {node.tls ? '开启' : '关闭'}</span>
            </div>
          </details>
        ))}
        {!preview.length && <p className="hint">没有可预览的节点。</p>}
      </div>
    </>
  )
}

export default function Subscription() {
  const [nodeLinks, setNodeLinks] = useState('')
  const [preferredIps, setPreferredIps] = useState('')
  const [namePrefix, setNamePrefix] = useState('')
  const [keepHost, setKeepHost] = useState(true)
  const [result, setResult] = useState<SubscriptionData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState('')
  const [actionError, setActionError] = useState<string | null>(null)
  const [history, setHistory] = useState<SubsHistoryItem[]>([])
  const [historyVersion, setHistoryVersion] = useState(0)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [confirmId, setConfirmId] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api.subsHistory().then(items => {
      if (cancelled) return
      setHistory(items)
      setHistoryError(null)
    }).catch((err: Error) => {
      if (!cancelled) setHistoryError(err.message)
    })
    return () => { cancelled = true }
  }, [historyVersion])

  async function showResult(id?: string) {
    setBusy(id ? '正在读取订阅' : '正在生成订阅')
    setConfirmId(null)
    setError(null)
    setActionError(null)
    setResult(null)
    try {
      const data = id ? await api.subsGet(id) : await api.subsGenerate({
        node_links: nodeLinks,
        preferred_ips: preferredIps,
        name_prefix: namePrefix,
        keep_original_host: keepHost,
      })
      setResult(data)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy('')
      setHistoryVersion(v => v + 1)
    }
  }

  async function download(target: string) {
    if (!result) return
    setActionError(null)
    setBusy('正在导出配置')
    try {
      const { blob, filename } = await api.subsDownload(result.sub_id, target)
      saveBlob(blob, filename)
    } catch (err) {
      setActionError(`导出 ${target} 失败 · ${(err as Error).message}`)
    } finally {
      setBusy('')
    }
  }

  async function deleteSub(id: string) {
    setActionError(null)
    setBusy('正在删除订阅')
    try {
      await api.subsDelete(id)
      setResult(cur => cur?.sub_id === id ? null : cur)
      setHistory(items => items.filter(item => item.id !== id))
      setHistoryVersion(v => v + 1)
    } catch (err) {
      setActionError(`删除失败 · ${(err as Error).message}`)
    } finally {
      setConfirmId(null)
      setBusy('')
    }
  }

  function edit(clear: boolean) {
    setActionError(null)
    setResult(null)
    if (clear) {
      setNodeLinks('')
      setPreferredIps('')
      setNamePrefix('')
      setKeepHost(true)
    }
  }

  const counts = result?.counts
  const title = busy || (result ? `${result.loaded ? '已载入' : '已生成'} ${result.counts.output_nodes} 个节点` : '订阅不可用')
  const status = busy ? 'running' : error ? 'failed' : result ? (result.warnings.length ? 'partial' : 'done') : null
  const ready = nodeLinks.trim() !== '' && preferredIps.trim() !== ''
  const detail = counts && result
    ? (counts.input_nodes != null && counts.endpoints != null
      ? `${counts.input_nodes} 个有效节点 × ${counts.endpoints} 个优选地址。 ` : '')
      + (result.loaded ? '来自订阅历史' : result.dedup ? '配置相同，已复用链接' : '已保存订阅') + ' · ' + result.sub_id
    : undefined

  useToolActivity(status, title, '订阅配置')
  useToolBusy(Boolean(busy))
  return (
    <div>
      <ToolHeader slug="subscription" />
      <div className="links-stack">
        {status && (
          <ProgressPanel title={title} status={status} detail={busy ? undefined : error || detail}
            actions={result && !busy && (
              <div className="row">
                {!result.loaded && <Button size="sm" onClick={() => edit(false)}>调整配置</Button>}
                <Button size="sm" onClick={() => edit(!result.loaded)}>{result.loaded ? '返回输入' : '新建订阅'}</Button>
              </div>
            )} />
        )}
        {actionError && <div className="note error" role="alert">{actionError}</div>}
        {result ? (
          <SubscriptionResult key={result.sub_id} result={result} disabled={Boolean(busy)} onExport={download} />
        ) : (
          <div>
            <div className="field">
              <label htmlFor="sub-nodes">节点链接或 Base64 订阅</label>
              <textarea id="sub-nodes" className="control" rows={5} disabled={Boolean(busy)}
                placeholder="粘贴 vmess、vless 或 trojan 链接，每行一条" value={nodeLinks}
                spellCheck={false} autoComplete="off" onChange={e => setNodeLinks(e.target.value)} />
            </div>
            <div className="links-columns">
              <div className="field">
                <label htmlFor="sub-ips">优选 IP 或域名 · 每行一个</label>
                <textarea id="sub-ips" className="control" rows={4} disabled={Boolean(busy)}
                  placeholder="192.0.2.10:443#备注" value={preferredIps}
                  spellCheck={false} onChange={e => setPreferredIps(e.target.value)} />
                <p className="hint">地址可带端口和备注。每个节点会依次使用所有优选地址。</p>
              </div>
              <div>
                <div className="field">
                  <label htmlFor="sub-prefix">节点名称前缀</label>
                  <input id="sub-prefix" className="control" disabled={Boolean(busy)} placeholder="可选"
                    value={namePrefix} onChange={e => setNamePrefix(e.target.value)} />
                </div>
                <label className="check">
                  <input type="checkbox" disabled={Boolean(busy)} checked={keepHost} onChange={e => setKeepHost(e.target.checked)} />
                  保留原始 Host / SNI
                </label>
              </div>
            </div>
            <Button variant="primary" disabled={!ready || Boolean(busy)} onClick={() => showResult()}>生成订阅</Button>
          </div>
        )}

        <section className="links-list">
          <h2>订阅历史</h2>
          {historyError && (
            <div className="note error">{historyError}
              <Button onClick={() => setHistoryVersion(v => v + 1)}>重新载入</Button>
            </div>
          )}
          {!historyError && history.length === 0 && <p className="hint">暂无已保存的订阅。</p>}
          {history.map(item => (
            <div className="links-row" key={item.id}>
              <ToolIcon slug="subscription" size={32} />
              <span className="grow">
                <strong>{item.name_prefix || item.id}</strong> · {item.node_count} 个节点
                <small><time dateTime={item.created_at}>{historyDate(item.created_at)}</time>{item.name_prefix && ` · ${item.id}`}</small>
              </span>
              {confirmId === item.id ? (
                <>
                  <span>删除后原链接将失效。</span>
                  <Button size="sm" variant="danger" onClick={() => deleteSub(item.id)} disabled={Boolean(busy)}>确认删除</Button>
                  <Button size="sm" onClick={() => setConfirmId(null)} disabled={Boolean(busy)}>取消</Button>
                </>
              ) : (
                <>
                  <Button size="sm" onClick={() => showResult(item.id)} disabled={Boolean(busy)}>载入</Button>
                  <Button size="sm" variant="ghost" onClick={() => setConfirmId(item.id)} disabled={Boolean(busy)}>删除</Button>
                </>
              )}
            </div>
          ))}
        </section>
      </div>
    </div>
  )
}
