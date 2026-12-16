import type { CSSProperties } from 'react'
import type { JobItem } from '../types/api'

export default function RemuxStrip({ items }: { items: JobItem[] }) {
  if (!items.length) return null
  return (
    <span className="remux-strip" aria-label="按文件顺序显示进度" style={{ '--segment-count': items.length } as CSSProperties}>
      {items.map((item, i) => (
        <span key={i} className={'segment-' + item.state} title={item.name}>
          <span style={{ width: (item.state === 'done' || item.state === 'failed' ? 100 : item.pct) + '%' }} />
        </span>
      ))}
    </span>
  )
}
