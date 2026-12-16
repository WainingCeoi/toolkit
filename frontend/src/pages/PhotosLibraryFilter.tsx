import { useState } from 'react'
import { api } from '../api'
import { useToolJob } from '../jobs'
import { useToolActivity } from '../toolHost'
import { DRY_STEPS, fileProgress } from '../fileProgress'
import FolderField from '../components/FolderField'
import JobPanel from '../components/JobPanel'
import ProgressPanel from '../components/ProgressPanel'
import Button from '../components/Button'
import ToolHeader from '../components/ToolHeader'
import { FileDetails, FileErrors, FileList } from '../components/FileReport'
import { formatBytes } from '../formatBytes'
import type { PhotoFilterPayload, PhotoFilterResult } from '../types/api'

// Keep these exclusions in sync with photofilter.DEFAULT_RULES.
const DEFAULT_RULES = `# 未列出的文件均保留。请勿排除 resources/renders/，其中包含编辑记录和渲染结果。
.DS_Store
# Photos 会重新构建搜索索引
database/search/
# 数据库快照已包含预写日志中的更改，不复制运行时文件
database/*.lock
database/*-wal
database/*-shm
# 缩略图和预览图需要 Photos 重新生成，必要时可修复图库
resources/derivatives/
resources/caches/
# 场景和人脸等分析缓存将自动重建
private/**/caches/
`

function Report({ result }: { result: PhotoFilterResult }) {
  const { verify, dry_run: dry, snapshots, snapshotted } = result
  const skipped = result.errors.some(error => error.startsWith('delete skipped:'))
  return (
    <>
      <FileDetails title="图库位置" rows={[
        ['源图库', result.source],
        ['精简副本', result.dest],
      ]} />
      <FileDetails title={dry ? '预演结果' : '执行结果'} rows={[
        ['计划保留', `${result.kept.files} 个文件 · ${formatBytes(result.kept.bytes)}`],
        ['计划排除', `${result.excluded.files} 个文件 · ${formatBytes(result.excluded.bytes)}`],
        ['数据库快照', dry ? `计划创建 ${snapshots.length} 个` : `已创建 ${snapshotted} / ${snapshots.length} 个`],
        ...(!dry ? [
          ['同步文件', `复制 ${result.copied} 个 · 跳过 ${result.skipped} 个`],
          ['目标清理', skipped ? '扫描不完整，已跳过' : `已清理 ${result.deleted.length} 项`],
        ] as [string, string][] : []),
        [dry ? '计划校验' : '副本校验', verify.ran
          ? `${verify.problems.length ? '发现 ' + verify.problems.length + ' 个问题' : '通过'} · ${verify.assets} 个项目，${verify.edited} 个已编辑`
          : '未完成校验'],
      ]} />
      <FileErrors title="处理错误" items={result.errors} />
      <FileErrors title="校验问题" items={verify.problems} />
      <details className="expander" open={dry}>
        <summary>源图库排除项 · {result.rules.length} 条规则</summary>
        <div className="body">
          {result.rules.length ? (
            <table className="table file-rules">
              <thead><tr><th scope="col">规则</th><th scope="col">文件数</th><th scope="col">大小</th></tr></thead>
              <tbody>
                {result.rules.map(rule => (
                  <tr key={rule.rule}><td>{rule.rule}</td><td>{rule.files}</td><td>{formatBytes(rule.bytes)}</td></tr>
                ))}
              </tbody>
            </table>
          ) : <p className="hint">未设排除规则，将同步所有内容。</p>}
          {snapshots.length > 0 && <p className="hint">计划创建快照的数据库 · {snapshots.join('、')}</p>}
        </div>
      </details>
      {result.deleted.length > 0 && (
        <details className="expander">
          <summary>目标端已清理 {result.deleted.length} 项</summary>
          <div className="body"><FileList title="已清理路径" paths={result.deleted} /></div>
        </details>
      )}
    </>
  )
}

export default function PhotosLibraryFilter() {
  const [source, setSource] = useState('~/Pictures/Photos Library.photoslibrary')
  const [dest, setDest] = useState('')
  const [rules, setRules] = useState(DEFAULT_RULES)
  const [confirm, setConfirm] = useState(false)
  const [submitted, setSubmitted] = useState<{ id: string; payload: PhotoFilterPayload } | null>(null)
  const { start, snapshot, running, error, newTask } = useToolJob<PhotoFilterResult>('/tools/photos-library-filter')
  const result = snapshot?.result
  const task = submitted && snapshot?.id === submitted.id ? submitted.payload : null
  const ready = source.trim() !== '' && dest.trim() !== '' && source.trim() !== dest.trim()
  const activeRules = rules.split('\n').filter(line => line.trim() && !line.trim().startsWith('#')).length
  const progress = snapshot && fileProgress(snapshot)
  const preview = progress?.status === 'done' && result?.dry_run && task
  const reviewTitle = '预演通过 · 等你确认'

  useToolActivity(preview && !running ? 'waiting' : null, reviewTitle, result?.dest)

  async function previewLibrary() {
    setConfirm(false)
    const payload = { source, dest, rules }
    const id = await start(() => api.photofilterDryRun(payload))
    if (id) setSubmitted({ id, payload })
  }

  async function writeLibrary() {
    // The restored report has no exclusion text. Never substitute the form's defaults.
    if (!preview || !result || !confirm || running) return
    setConfirm(false)
    const payload = { source: result.source, dest: result.dest, rules: preview.rules }
    const id = await start(() => api.photofilterRun(payload))
    if (id) setSubmitted({ id, payload })
  }

  function edit() {
    setConfirm(false)
    if (result) {
      setSource(result.source)
      setDest(result.dest)
    }
    newTask()
  }

  return (
    <div>
      <ToolHeader slug="photos-library-filter" />
      <div className="file-workspace">
        {running && snapshot?.state !== 'running' ? (
          <ProgressPanel status="running" title={preview ? '正在提交写入任务' : '正在提交预演任务'} />
        ) : snapshot && progress ? (
          <JobPanel
            snapshot={snapshot}
            {...progress}
            {...(preview ? { status: 'waiting', title: reviewTitle, steps: DRY_STEPS, step: 2 } as const : {})}
            stopHint={snapshot.progress?.phase.startsWith('dry-')
              ? '预演会中断，不写入目标图库。'
              : '已经写入或清理的内容不会自动还原。请重新预演后同步并校验。'}
            actions={!running && !result?.dry_run && <Button size="sm" onClick={edit}>新建任务</Button>}
          >
            {task && running && <FileDetails title="图库位置" rows={[['源图库', task.source], ['精简副本', task.dest]]} />}
            {result && <Report result={result} />}
            {preview ? (
              <>
                <p className="note warn">写入时会重新扫描源图库，清理目标端计划外的内容。预演未统计将被清理的目标文件。</p>
                <label className="check">
                  <input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} />
                  我已核对源图库和目标路径，允许写入副本并删除目标端多余的内容。
                </label>
                <div className="row file-actions">
                  <Button variant="primary" disabled={!confirm} onClick={writeLibrary}>确认写入副本</Button>
                  <Button onClick={edit}>调整规则</Button>
                </div>
              </>
            ) : result?.dry_run && (
              <div className="row file-actions">
                <Button onClick={edit}>重新设置预演</Button>
                <span className="file-message">{progress.status === 'partial' ? '请修正预演发现的问题，校验通过后再写入。' : '请重新核对排除规则并完成预演后再写入。'}</span>
              </div>
            )}
          </JobPanel>
        ) : (
          <>
            <div className="file-pair">
              <FolderField label="源图库（只读）" value={source} onChange={setSource} placeholder="~/Pictures/Photos Library.photoslibrary" startDir="~/Pictures" packages />
              <FolderField label="目标图库" value={dest} onChange={setDest} placeholder="~/Pictures/旅行副本.photoslibrary" startDir="~/Pictures" packages />
            </div>
            <p className="file-message">目标图库须位于源图库之外，名称以 .photoslibrary 结尾。如目标不存在，写入时会创建。</p>
            <details className="expander">
              <summary>排除规则 · {activeRules} 条{rules !== DEFAULT_RULES && ' · 已修改'}</summary>
              <div className="body">
                <textarea aria-label="排除规则" className="control" rows={14} value={rules} onChange={e => setRules(e.target.value)} spellCheck={false} wrap="off" />
                <p className="hint">每行一条。末尾 / 排除整个目录，开头 / 从根目录匹配，* 和 ? 匹配单层，** 可跨层，# 表示注释。</p>
              </div>
            </details>
            <div className="row">
              <Button variant="primary" onClick={previewLibrary} disabled={!ready}>开始预演</Button>
              <span className="file-message">预演只制定并校验计划，确认写入后才会更改目标图库。</span>
            </div>
          </>
        )}
        {error && <div className="note error" role="alert">{error}</div>}
      </div>
    </div>
  )
}
