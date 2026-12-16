import { useState } from 'react'
import { api } from '../api'
import DocumentBatch from './DocumentBatch'

export default function DocToMarkdown() {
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
        <summary>转换设置</summary>
        <div className="body">
          <div className="row">
            <div className="field grow">
              <label htmlFor="docmd-tier">解析质量</label>
              <select id="docmd-tier" className="control" value={tier} onChange={e => setTier(e.target.value)}>
                <option value="flash">Flash · 快速预览</option>
                <option value="basic">基础 · 识别文字、公式和表格</option>
                <option value="standard">标准 · 适合复杂排版</option>
                <option value="advanced">高级 · 保留更多细节</option>
              </select>
            </div>
            <div className="field grow">
              <label htmlFor="docmd-ocr-mode">文字识别</label>
              <select id="docmd-ocr-mode" className="control" value={ocrMode} onChange={e => setOcrMode(e.target.value)}>
                <option value="auto">自动选择</option>
                <option value="txt">提取文字 · 电子版 PDF</option>
                <option value="ocr">OCR · 扫描件</option>
              </select>
            </div>
          </div>
          <label className="check">
            <input type="checkbox" checked={imageAnalysis} onChange={e => setImageAnalysis(e.target.checked)} />
            分析图片和图表
          </label>
          <p className="hint">高级模式和图表分析耗时较长。Office 文档固定使用 Flash 模式。</p>
        </div>
      </details>
      <p className="hint">
        使用 <a href="https://github.com/opendatalab/MinerU" target="_blank" rel="noreferrer">MinerU</a>
        {' '}提取文字、表格、公式和图片，打包为 ZIP。首次运行可能需要下载模型。
      </p>
    </DocumentBatch>
  )
}
