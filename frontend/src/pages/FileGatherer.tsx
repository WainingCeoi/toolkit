import { useState } from 'react'
import { api } from '../api'
import { useToolJob } from '../jobs'
import { fileProgress } from '../fileProgress'
import FolderField from '../components/FolderField'
import JobPanel from '../components/JobPanel'
import ProgressPanel from '../components/ProgressPanel'
import CodeBox from '../components/CodeBox'
import Button from '../components/Button'
import ToolHeader from '../components/ToolHeader'
import { FileDetails, FileErrors, FileList } from '../components/FileReport'
import type { GatherResult, GatherStartPayload } from '../types/api'

// Mirrors the backend's presets; keep them in sync.
const FILE_TYPE_PRESETS: Record<string, string[]> = {
  Video: ['*.mkv', '*.mp4', '*.mov', '*.ts', '*.m2ts', '*.flv', '*.avi', '*.webm', '*.m4v', '*.wmv', '*.mpg', '*.mpeg'],
  Audio: ['*.mp3', '*.flac', '*.aac', '*.wav', '*.m4a', '*.ogg', '*.opus', '*.wma'],
  Image: ['*.jpg', '*.jpeg', '*.png', '*.gif', '*.heic', '*.webp', '*.bmp', '*.tiff'],
  Subtitle: ['*.srt', '*.ass', '*.ssa', '*.sub', '*.vtt'],
  Document: ['*.pdf', '*.docx', '*.doc', '*.txt', '*.epub', '*.pptx', '*.xlsx', '*.nfo'],
  Archive: ['*.zip', '*.rar', '*.7z', '*.tar', '*.gz', '*.bz2'],
}
const LABELS: Record<string, string> = {
  Video: '视频', Audio: '音频', Image: '图片', Document: '文档', Archive: '压缩包', Subtitle: '字幕',
}

function normalizePattern(token: string): string | null {
  const t = token.trim()
  if (!t) return null
  if (t.includes('*') || t.includes('?')) return t
  return `*.${t.replace(/^\.+/, '')}`
}

export default function FileGatherer() {
  const [source, setSource] = useState('~/Desktop')
  const [target, setTarget] = useState('')
  const [selected, setSelected] = useState<string[]>(['Video'])
  const [custom, setCustom] = useState('')
  const [submitted, setSubmitted] = useState<{ id: string; payload: GatherStartPayload } | null>(null)
  const { start, snapshot, running, error, newTask } = useToolJob<GatherResult>('/tools/file-gatherer')
  const patterns = new Set(selected.flatMap(key => FILE_TYPE_PRESETS[key]))
  for (const token of custom.split(/[,\s]+/)) {
    const pattern = normalizePattern(token)
    if (pattern) patterns.add(pattern)
  }
  const ready = source.trim() && target.trim() && source.trim() !== target.trim() && patterns.size > 0

  async function run() {
    const payload = { source, target, categories: selected, custom }
    const id = await start(() => api.gatherStart(payload))
    if (id) setSubmitted({ id, payload })
  }

  const task = submitted && snapshot?.id === submitted.id ? submitted.payload : null
  const result = snapshot?.result
  return (
    <div>
      <ToolHeader slug="file-gatherer" />
      <div className="file-workspace">
        {running && !snapshot ? (
          <ProgressPanel status="running" title="正在提交归集任务" detail={source} />
        ) : snapshot ? (
          <JobPanel
            snapshot={snapshot}
            {...fileProgress(snapshot)}
            stopHint="正在移动的文件可能会完成。已移动的文件留在目标目录，不会自动还原。"
            actions={!running && <Button size="sm" onClick={newTask}>新建任务</Button>}
          >
            {result && <>
              <FileErrors title="移动失败" items={result.failed} />
              <FileErrors title="未能扫描的位置" items={result.scan_errors} />
              {result.moved.length > 0 && (
                <FileList title="已移动文件 · 原文件名" paths={result.moved} />
              )}
            </>}
            {task && (
              <FileDetails title="归集设置" rows={[
                ['来源目录', task.source],
                ['移动到', task.target],
                ['文件类型', [...(task.categories ?? []).map(name => LABELS[name]), task.custom].filter(Boolean).join('、')],
                ['重名处理', '自动编号，不覆盖已有文件'],
              ]} />
            )}
          </JobPanel>
        ) : (
          <>
            <div className="file-pair">
              <FolderField label="来源目录" value={source} onChange={setSource} startDir="~/Desktop" placeholder="~/Downloads" />
              <FolderField label="移动到" value={target} onChange={setTarget} startDir="~/Desktop" placeholder="选择来源目录外的文件夹" />
            </div>
            <div role="group" aria-labelledby="gather-cats">
              <h2 id="gather-cats">文件类型</h2>
              <div className="row file-checks">
                {Object.entries(LABELS).map(([name, label]) => (
                  <label className="check" key={name}>
                    <input
                      type="checkbox"
                      checked={selected.includes(name)}
                      onChange={event => setSelected(event.target.checked
                        ? [...selected, name] : selected.filter(item => item !== name))}
                    />
                    {label}
                  </label>
                ))}
              </div>
            </div>
            <div className="field">
              <label htmlFor="gather-custom">自定义扩展名或匹配规则（可选）</label>
              <input
                id="gather-custom"
                className="control"
                value={custom}
                onChange={e => setCustom(e.target.value)}
                placeholder="srt, *.nfo, report*.pdf"
                spellCheck={false}
              />
              <p className="hint">用逗号或空格分隔，支持 * 和 ? 通配符。</p>
            </div>
            {patterns.size ? (
              <details className="expander">
                <summary>查看全部匹配规则 · {patterns.size} 条</summary>
                <div className="body"><CodeBox text={[...patterns].sort().join(', ')} /></div>
              </details>
            ) : <p className="file-message">请至少选择一种文件类型或输入一条匹配规则。</p>}
            <p className="file-message">将递归扫描子文件夹并直接移动匹配文件，重名文件自动编号。目标目录必须位于来源目录之外。</p>
            <div className="row">
              <Button variant="primary" loading={running} disabled={running || !ready} onClick={run}>扫描并移动</Button>
            </div>
          </>
        )}
        {error && <div className="note error" role="alert">{error}</div>}
      </div>
    </div>
  )
}
