import type { CSSProperties } from 'react'
import { TOOL_DETAILS } from '../tools'
import type { ToolSlug } from '../pages'
import Icon from './Icon'

export default function ToolIcon({ slug, size = 37 }: { slug: ToolSlug; size?: number }) {
  const { icon, color } = TOOL_DETAILS[slug]
  return (
    <span className="tool-icon" style={{ '--tone': color, width: size, height: size } as CSSProperties}>
      <Icon name={icon} size={Math.round(size * 0.54)} />
    </span>
  )
}
