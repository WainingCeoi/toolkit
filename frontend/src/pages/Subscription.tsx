import { useEffect, useState } from 'react'
import { counted, useI18n, type Language } from '../i18n'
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
  'raw (Shadowrocket / V2rayN)': 'Raw', clash: 'Clash', surge: 'Surge',
}

const subscriptionErrors = new Map([
  ['That subscription no longer exists.', '订阅已不存在。'],
  ['No nodes can be exported to Clash.', '没有可以导出到 Clash 的节点。'],
  ['Surge export currently supports VMess / Trojan nodes only.', '导出 Surge 配置仅支持 VMess 和 Trojan 节点。'],
  ["VMess link is missing 'add' or 'id'", 'VMess 链接缺少 add 或 id。'],
  ['VLESS link is missing host or UUID', 'VLESS 链接缺少主机名或 UUID。'],
  ['Trojan link is missing host or password', 'Trojan 链接缺少主机名或密码。'],
  ['Only vmess://, vless://, and trojan:// links are supported', '仅支持 vmess://、vless:// 和 trojan:// 链接。'],
  ['No usable nodes were parsed.', '没有解析出可用节点。'],
  ['Optimized address is empty', '优选地址为空。'],
  ['Enter at least one optimized IP or domain.', '请填写至少一个优选 IP 或域名。'],
  ['No usable optimized addresses were parsed.', '没有解析出可用的优选地址。'],
])

function useSubscriptionText() {
  const { t, language, errorText } = useI18n()
  function describe(message: string): string {
    if (language === 'en') return message
    const failed = /^(Line|Optimized address) (\d+) failed to parse: (.*)$/.exec(message)
    if (failed) {
      const where = failed[1] === 'Line' ? `第 ${failed[2]} 行` : `第 ${failed[2]} 个优选地址`
      return `${where}解析失败 · ${describe(failed[3])}`
    }
    const node = /^Node '(.*)' has no Host\/SNI\/original domain/.exec(message)
    if (node) return `节点「${node[1]}」没有 Host、SNI 或原始域名。替换为优选 IP 后 TLS 握手可能失败。`
    return subscriptionErrors.get(message) ?? errorText(message)
      .replace(/^Invalid port: /, '端口无效 · ')
      .replace(/^Invalid IPv6 address format: /, 'IPv6 地址格式无效 · ')
      .replace(/^Invalid address: /, '地址无效 · ')
  }
  return { t, language, describe }
}

function historyDate(value: string, language: Language): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(language === 'zh' ? 'zh-CN' : 'en', {
    year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  })
}

function SubscriptionResult({ result, disabled, onExport }: {
  result: SubscriptionData
  disabled: boolean
  onExport: (target: string) => void
}) {
  const { t, describe } = useSubscriptionText()
  const [selected, setSelected] = useState(0)
  const [expanded, setExpanded] = useState(false)
  const urls = Object.entries(result.urls)
  const link = urls[selected]
  const preview = expanded ? result.preview : result.preview.slice(0, 4)
  return (
    <>
      {result.warnings.length > 0 && (
        <div className="note warn" style={{ whiteSpace: 'pre-line' }}>{result.warnings.map(describe).join('\n')}</div>
      )}
      <div>
        <div className="row">
          <h2 className="grow">{t('订阅链接', 'Subscription links')}</h2>
          <div className="links-modes" role="group" aria-label={t('链接格式', 'Link format')}>
            {urls.map(([label], i) => (
              <button key={label} type="button" aria-pressed={i === selected} onClick={() => setSelected(i)}>
                {label === 'auto' ? t('自动', 'Auto') : linkNames[label] ?? label}
              </button>
            ))}
          </div>
        </div>
        {link && <CodeBox key={link[0]} text={link[1]} />}
        <p className="hint">{t('链接和二维码可用于导入配置，可能包含访问令牌，请勿公开。', 'Use a link or QR code to import the configuration. Keep both private as they may contain an access token.')}</p>
        <details className="expander">
          <summary>{t('显示订阅二维码 · Raw / Shadowrocket', 'Show QR code · Raw / Shadowrocket')}</summary>
          <div className="body">
            <img src={api.subsQrUrl(result.sub_id)} width={200} alt={t('Raw 订阅二维码', 'Raw subscription QR code')} />
          </div>
        </details>
        <div className="row">
          {formats.map(({ target, label, ext }) => (
            <Button key={target} disabled={disabled} onClick={() => onExport(target)}>
              <Icon name="download" size={15} /> {t('导出', 'Export')} {label} {ext}
            </Button>
          ))}
        </div>
      </div>
      <div className="links-list">
        <div className="row">
          <h2 className="grow">{t('节点预览', 'Node preview')}</h2>
          <span className="hint">{t('显示', 'Showing')} {preview.length} / {result.counts.output_nodes}</span>
          {result.preview.length > 4 && (
            <Button size="sm" variant="ghost" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
              {expanded ? t('收起', 'Collapse') : t(`展开 ${result.preview.length} 个预览`, `Show all ${result.preview.length}`)}
            </Button>
          )}
        </div>
        {preview.map((node, i) => (
          <details className="node-preview" key={i}>
            <summary className="links-row">
              <ToolIcon slug="subscription" size={31} />
              <strong className="grow">{String(node.name ?? t('未命名节点', 'Unnamed node'))}</strong>
              <span>{String(node.server)}:{String(node.port)}</span>
              <Icon name="chevron" size={15} />
            </summary>
            <div className="row">
              <span>{String(node.type ?? '')} · {String(node.network ?? '')}</span>
              <span>Host · {String(node.host || t('无', 'None'))}</span>
              <span>SNI · {String(node.sni || t('无', 'None'))}</span>
              <span>TLS · {node.tls ? t('开启', 'On') : t('关闭', 'Off')}</span>
            </div>
          </details>
        ))}
        {!preview.length && <p className="hint">{t('没有可预览的节点。', 'No nodes to preview.')}</p>}
      </div>
    </>
  )
}

export default function Subscription() {
  const { t, language, describe } = useSubscriptionText()
  const operations = {
    load: t('正在读取订阅', 'Loading subscription'),
    generate: t('正在生成订阅', 'Generating subscription'),
    export: t('正在导出配置', 'Exporting configuration'),
    delete: t('正在删除订阅', 'Deleting subscription'),
  }
  const [nodeLinks, setNodeLinks] = useState('')
  const [preferredIps, setPreferredIps] = useState('')
  const [namePrefix, setNamePrefix] = useState('')
  const [keepHost, setKeepHost] = useState(true)
  const [result, setResult] = useState<SubscriptionData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<keyof typeof operations | null>(null)
  const [actionError, setActionError] = useState<{ message: string; target?: string } | null>(null)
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
    setBusy(id ? 'load' : 'generate')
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
      setBusy(null)
      setHistoryVersion(v => v + 1)
    }
  }

  async function download(target: string) {
    if (!result) return
    setActionError(null)
    setBusy('export')
    try {
      const { blob, filename } = await api.subsDownload(result.sub_id, target)
      saveBlob(blob, filename)
    } catch (err) {
      setActionError({ target, message: (err as Error).message })
    } finally {
      setBusy(null)
    }
  }

  async function deleteSub(id: string) {
    setActionError(null)
    setBusy('delete')
    try {
      await api.subsDelete(id)
      setResult(cur => cur?.sub_id === id ? null : cur)
      setHistory(items => items.filter(item => item.id !== id))
      setHistoryVersion(v => v + 1)
    } catch (err) {
      setActionError({ message: (err as Error).message })
    } finally {
      setConfirmId(null)
      setBusy(null)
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
  const title = busy ? operations[busy]
    : result ? t(`${result.loaded ? '已载入' : '已生成'} ${result.counts.output_nodes} 个节点`,
      `${result.loaded ? 'Loaded' : 'Generated'} ${counted(result.counts.output_nodes, 'node')}`)
    : t('订阅不可用', 'Subscription unavailable')
  const status = busy ? 'running' : error ? 'failed' : result ? (result.warnings.length ? 'partial' : 'done') : null
  const ready = nodeLinks.trim() !== '' && preferredIps.trim() !== ''
  const detail = counts && result
    ? (counts.input_nodes != null && counts.endpoints != null
      ? t(`${counts.input_nodes} 个有效节点 × ${counts.endpoints} 个优选地址。 `,
        `${counted(counts.input_nodes, 'valid node')} × ${counted(counts.endpoints, 'optimized address', 'optimized addresses')}. `) : '')
      + (result.loaded ? t('来自订阅历史', 'Loaded from history') : result.dedup ? t('配置相同，已复用链接', 'Reused the link for this configuration') : t('已保存订阅', 'Subscription saved')) + ' · ' + result.sub_id
    : undefined

  useToolActivity(status, title, t('订阅配置', 'Subscription settings'))
  useToolBusy(Boolean(busy))
  return (
    <div>
      <ToolHeader slug="subscription" />
      <div className="links-stack">
        {status && (
          <ProgressPanel title={title} status={status} detail={busy ? undefined : error ? describe(error) : detail}
            actions={result && !busy && (
              <div className="row">
                {!result.loaded && <Button size="sm" onClick={() => edit(false)}>{t('调整配置', 'Edit configuration')}</Button>}
                <Button size="sm" onClick={() => edit(!result.loaded)}>{result.loaded ? t('返回输入', 'Back to input') : t('新建订阅', 'New subscription')}</Button>
              </div>
            )} />
        )}
        {actionError && <div className="note error" role="alert">
          {actionError.target
            ? t(`导出 ${actionError.target} 失败`, `Could not export ${actionError.target}`)
            : t('删除失败', 'Could not delete subscription')} · {describe(actionError.message)}
        </div>}
        {result ? (
          <SubscriptionResult key={result.sub_id} result={result} disabled={Boolean(busy)} onExport={download} />
        ) : (
          <div>
            <div className="field">
              <label htmlFor="sub-nodes">{t('节点链接或 Base64 订阅', 'Node links or Base64 subscription')}</label>
              <textarea id="sub-nodes" className="control" rows={5} disabled={Boolean(busy)}
                placeholder={t('粘贴 vmess、vless 或 trojan 链接，每行一条', 'Paste vmess, vless or trojan links, one per line')} value={nodeLinks}
                spellCheck={false} autoComplete="off" onChange={e => setNodeLinks(e.target.value)} />
            </div>
            <div className="links-columns">
              <div className="field">
                <label htmlFor="sub-ips">{t('优选 IP 或域名 · 每行一个', 'Optimized IPs or domains · One per line')}</label>
                <textarea id="sub-ips" className="control" rows={4} disabled={Boolean(busy)}
                  placeholder={t('192.0.2.10:443#备注', '192.0.2.10:443#Note')} value={preferredIps}
                  spellCheck={false} onChange={e => setPreferredIps(e.target.value)} />
                <p className="hint">{t('地址可带端口和备注。每个节点会依次使用所有优选地址。', 'A port and note are optional. Each node will use every address.')}</p>
              </div>
              <div>
                <div className="field">
                  <label htmlFor="sub-prefix">{t('节点名称前缀', 'Node name prefix')}</label>
                  <input id="sub-prefix" className="control" disabled={Boolean(busy)} placeholder={t('可选', 'Optional')}
                    value={namePrefix} onChange={e => setNamePrefix(e.target.value)} />
                </div>
                <label className="check">
                  <input type="checkbox" disabled={Boolean(busy)} checked={keepHost} onChange={e => setKeepHost(e.target.checked)} />
                  {t('保留原始 Host / SNI', 'Keep original Host / SNI')}
                </label>
              </div>
            </div>
            <Button variant="primary" disabled={!ready || Boolean(busy)} onClick={() => showResult()}>{t('生成订阅', 'Generate subscription')}</Button>
          </div>
        )}

        <section className="links-list">
          <h2>{t('订阅历史', 'Subscription history')}</h2>
          {historyError && (
            <div className="note error">{describe(historyError)}
              <Button onClick={() => setHistoryVersion(v => v + 1)}>{t('重新载入', 'Reload')}</Button>
            </div>
          )}
          {!historyError && history.length === 0 && <p className="hint">{t('暂无已保存的订阅。', 'No saved subscriptions yet.')}</p>}
          {history.map(item => (
            <div className="links-row" key={item.id}>
              <ToolIcon slug="subscription" size={32} />
              <span className="grow">
                <strong>{item.name_prefix || item.id}</strong> · {t(`${item.node_count} 个节点`, counted(item.node_count, 'node'))}
                <small><time dateTime={item.created_at}>{historyDate(item.created_at, language)}</time>{item.name_prefix && ` · ${item.id}`}</small>
              </span>
              {confirmId === item.id ? (
                <>
                  <span>{t('删除后原链接将失效。', 'Deleting this subscription will disable the link.')}</span>
                  <Button size="sm" variant="danger" onClick={() => deleteSub(item.id)} disabled={Boolean(busy)}>{t('确认删除', 'Confirm deletion')}</Button>
                  <Button size="sm" onClick={() => setConfirmId(null)} disabled={Boolean(busy)}>{t('取消', 'Cancel')}</Button>
                </>
              ) : (
                <>
                  <Button size="sm" onClick={() => showResult(item.id)} disabled={Boolean(busy)}>{t('载入', 'Load')}</Button>
                  <Button size="sm" variant="ghost" onClick={() => setConfirmId(item.id)} disabled={Boolean(busy)}>{t('删除', 'Delete')}</Button>
                </>
              )}
            </div>
          ))}
        </section>
      </div>
    </div>
  )
}
