import { useContext } from 'react'
import { useI18n } from '../i18n'
import { ToolBackContext } from '../toolHost'
import type { ToolSlug } from '../pages'
import { TOOL_DETAILS } from '../tools'
import Icon from './Icon'

export default function ToolHeader({ slug }: { slug: ToolSlug }) {
  const back = useContext(ToolBackContext)
  const { t } = useI18n()
  return (
    <header className="page-head">
      <button type="button" className="icon-button" aria-label={t('返回', 'Back')} onClick={back}><Icon name="back" /></button>
      <h1>{t(...TOOL_DETAILS[slug].title)}</h1>
    </header>
  )
}
