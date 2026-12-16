import { useState } from 'react'
import { copyText } from '../clipboard'
import { useI18n } from '../i18n'

type CopyStatus = 'idle' | 'copied' | 'failed'

export default function CodeBox({ text }: { text: string }) {
  const { t } = useI18n()
  const [status, setStatus] = useState<CopyStatus>('idle')

  async function copy() {
    try {
      await copyText(text)
      setStatus('copied')
    } catch {
      setStatus('failed')
    }
    setTimeout(() => setStatus('idle'), 1500)
  }

  const label = status === 'copied' ? t('已复制', 'Copied') : status === 'failed' ? t('请手动复制', 'Copy manually') : t('复制', 'Copy')

  return (
    <div className="codebox">
      <button type="button" className="copybtn" onClick={copy}>
        {label}
      </button>
      {text}
    </div>
  )
}
