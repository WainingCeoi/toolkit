import { useContext } from 'react'
import { ToolBackContext } from '../toolHost'
import type { ToolSlug } from '../pages'
import { TOOL_DETAILS } from '../tools'
import Icon from './Icon'

export default function ToolHeader({ slug }: { slug: ToolSlug }) {
  const back = useContext(ToolBackContext)
  return (
    <header className="page-head">
      <button type="button" className="icon-button" aria-label="返回" onClick={back}><Icon name="back" /></button>
      <h1>{TOOL_DETAILS[slug].title}</h1>
    </header>
  )
}
