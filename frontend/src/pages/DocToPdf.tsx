import { useEffect, useState } from 'react'
import { useI18n } from '../i18n'
import { api } from '../api'
import Button from '../components/Button'
import DocumentBatch from './DocumentBatch'

export default function DocToPdf() {
  const { t } = useI18n()
  const [available, setAvailable] = useState<boolean | null>(null)

  function checkOffice() {
    api.health().then(h => setAvailable(h.soffice)).catch(() => setAvailable(null))
  }

  useEffect(checkOffice, [])

  return (
    <DocumentBatch slug="doc-to-pdf" accept=".docx" convert={api.docToPdf} unavailable={available === false}>
      {available === false && (
        <div className="note warn">
          {t('未找到 LibreOffice。请先安装', 'LibreOffice is missing. Install it with')} <code>brew install --cask libreoffice</code>{t('。', '.')}
          <Button variant="ghost" size="sm" onClick={checkOffice}>{t('重新检查', 'Check again')}</Button>
        </div>
      )}
      <p className="hint">
        {t('接受修订并移除批注后，使用 LibreOffice 批量转换。保留原件，每份文档生成一个 PDF，打包为 ZIP。',
          'Toolkit accepts tracked changes and removes comments before converting copies in LibreOffice. Download one PDF per document in a ZIP file.')}
      </p>
    </DocumentBatch>
  )
}
