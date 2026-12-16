import { useState, type ReactNode } from 'react'
import { useI18n } from '../i18n'
import type { NamedFailure } from '../types/api'
import Button from './Button'
import CodeBox from './CodeBox'
import ToolIcon from './ToolIcon'
import './file-report.css'

export function FileDetails({ title, rows }: { title: string; rows: [string, ReactNode][] }) {
  return (
    <section className="file-section">
      <h2>{title}</h2>
      <dl className="file-kv">
        {rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
      </dl>
    </section>
  )
}

const PAGE_SIZE = 20

export function FileList({ title, paths }: { title: string; paths: string[] }) {
  const { t } = useI18n()
  const [start, setStart] = useState(0)
  const end = Math.min(start + PAGE_SIZE, paths.length)
  const page = paths.slice(start, end)
  return (
    <section className="file-section">
      <div className="row file-page-head">
        <h2>{title}</h2>
        {paths.length > PAGE_SIZE && (
          <div className="row">
            <span aria-live="polite">{start + 1}–{end} / {paths.length}</span>
            <Button size="sm" onClick={() => setStart(start - PAGE_SIZE)} disabled={start === 0}>{t('上一页', 'Previous')}</Button>
            <Button size="sm" onClick={() => setStart(end)} disabled={end === paths.length}>{t('下一页', 'Next')}</Button>
          </div>
        )}
      </div>
      <ul key={start} className="file-paths">
        {page.map((path, i) => {
          const split = path.lastIndexOf('/', path.length - 2) + 1
          return (
            <li key={start + i}>
              <ToolIcon slug="file-gatherer" size={30} />
              <span>{path.slice(split)}</span>
              <small>{path.slice(0, split)}</small>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

export function FileErrors({ title, items }: { title: string; items: NamedFailure[] | string[] }) {
  const { errorText } = useI18n()
  if (!items.length) return null
  return (
    <details className="expander file-errors" open>
      <summary>{title} · {items.length}</summary>
      <div className="body">
        <CodeBox text={items.map(f => typeof f === 'string' ? errorText(f) : `${f.name} · ${errorText(f.error)}`).join('\n')} />
      </div>
    </details>
  )
}
