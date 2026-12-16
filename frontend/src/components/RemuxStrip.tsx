import type { CSSProperties } from 'react'
import { useI18n } from '../i18n'
import type { JobItem } from '../types/api'

export default function RemuxStrip({ items }: { items: JobItem[] }) {
  const { t } = useI18n()
  if (!items.length) return null
  return (
    <span className="remux-strip" aria-label={t('按文件顺序显示进度', 'Progress in file order')} style={{ '--segment-count': items.length } as CSSProperties}>
      {items.map((item, i) => (
        <span key={i} className={'segment-' + item.state} title={item.name}>
          <span style={{ width: (item.state === 'done' || item.state === 'failed' ? 100 : item.pct) + '%' }} />
        </span>
      ))}
    </span>
  )
}
