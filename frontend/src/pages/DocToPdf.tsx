import { useEffect, useState } from 'react'
import { api } from '../api'
import Button from '../components/Button'
import DocumentBatch from './DocumentBatch'

export default function DocToPdf() {
  const [available, setAvailable] = useState<boolean | null>(null)

  function checkOffice() {
    api.health().then(h => setAvailable(h.soffice)).catch(() => setAvailable(null))
  }

  useEffect(checkOffice, [])

  return (
    <DocumentBatch slug="doc-to-pdf" accept=".docx" convert={api.docToPdf} unavailable={available === false}>
      {available === false && (
        <div className="note warn">
          未找到 LibreOffice。请先安装 <code>brew install --cask libreoffice</code>。
          <Button variant="ghost" size="sm" onClick={checkOffice}>重新检查</Button>
        </div>
      )}
      <p className="hint">
        接受修订并移除批注后，使用 LibreOffice 批量转换。保留原件，每份文档生成一个 PDF，打包为 ZIP。
      </p>
    </DocumentBatch>
  )
}
