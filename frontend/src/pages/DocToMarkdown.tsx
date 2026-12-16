import { useState } from 'react'
import { useI18n } from '../i18n'
import { api } from '../api'
import DocumentBatch from './DocumentBatch'

export default function DocToMarkdown() {
  const { t } = useI18n()
  const [tier, setTier] = useState('standard')
  const [ocrMode, setOcrMode] = useState('auto')
  const [imageAnalysis, setImageAnalysis] = useState(true)

  function convert(form: FormData) {
    form.append('tier', tier)
    form.append('ocr_mode', ocrMode)
    form.append('image_analysis', String(imageAnalysis))
    return api.docToMarkdown(form)
  }

  return (
    <DocumentBatch slug="doc-to-markdown" accept=".pdf,.png,.jpg,.jpeg,.docx,.pptx,.xlsx" convert={convert}>
      <details className="expander">
        <summary>{t('转换设置', 'Conversion settings')}</summary>
        <div className="body">
          <div className="row">
            <div className="field grow">
              <label htmlFor="docmd-tier">{t('解析质量', 'Parsing quality')}</label>
              <select id="docmd-tier" className="control" value={tier} onChange={e => setTier(e.target.value)}>
                <option value="flash">{t('Flash · 快速预览', 'Flash · Quick preview')}</option>
                <option value="basic">{t('基础 · 识别文字、公式和表格', 'Basic · Text, formulas, and tables')}</option>
                <option value="standard">{t('标准 · 适合复杂排版', 'Standard · Complex layouts')}</option>
                <option value="advanced">{t('高级 · 保留更多细节', 'Advanced · Extra detail')}</option>
              </select>
            </div>
            <div className="field grow">
              <label htmlFor="docmd-ocr-mode">{t('文字识别', 'Text recognition')}</label>
              <select id="docmd-ocr-mode" className="control" value={ocrMode} onChange={e => setOcrMode(e.target.value)}>
                <option value="auto">{t('自动选择', 'Auto')}</option>
                <option value="txt">{t('提取文字 · 电子版 PDF', 'Extract text · Digital PDFs')}</option>
                <option value="ocr">{t('OCR · 扫描件', 'OCR · Scanned documents')}</option>
              </select>
            </div>
          </div>
          <label className="check">
            <input type="checkbox" checked={imageAnalysis} onChange={e => setImageAnalysis(e.target.checked)} />
            {t('分析图片和图表', 'Analyze images and charts')}
          </label>
          <p className="hint">
            {t('高级模式和图表分析耗时较长。Office 文档固定使用 Flash 模式。',
              'Advanced mode and image analysis take longer. Office documents always use Flash mode.')}
          </p>
        </div>
      </details>
      <p className="hint">
        <a href="https://github.com/opendatalab/MinerU" target="_blank" rel="noreferrer">MinerU</a>
        {' '}{t('会提取文字、表格、公式和图片，打包为 ZIP。首次运行可能需要下载模型。',
          'extracts text, tables, formulas, and images into a ZIP file. It may download models on the first run.')}
      </p>
    </DocumentBatch>
  )
}
