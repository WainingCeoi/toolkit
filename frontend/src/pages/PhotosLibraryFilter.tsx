import { useState } from 'react'
import { api } from '../api'
import { counted, useI18n, type Translate } from '../i18n'
import { useToolJob } from '../jobs'
import { useToolActivity } from '../toolHost'
import { drySteps, fileProgress } from '../fileProgress'
import FolderField from '../components/FolderField'
import JobPanel from '../components/JobPanel'
import ProgressPanel from '../components/ProgressPanel'
import Button from '../components/Button'
import ToolHeader from '../components/ToolHeader'
import { FileDetails, FileErrors, FileList } from '../components/FileReport'
import { formatBytes } from '../formatBytes'
import type { PhotoFilterPayload, PhotoFilterResult } from '../types/api'

// Keep these exclusions in sync with photofilter.DEFAULT_RULES.
const defaultRules = (t: Translate) => `# ${t('未列出的文件均保留。请勿排除 resources/renders/，其中包含编辑记录和渲染结果。',
  'Keep unlisted files. Keep resources/renders/ for edit history and rendered images.')}
.DS_Store
# ${t('Photos 会重新构建搜索索引', 'Photos rebuilds the search index')}
database/search/
# ${t('数据库快照已包含预写日志中的更改，不复制运行时文件', 'Snapshots include pending changes. Skip runtime files.')}
database/*.lock
database/*-wal
database/*-shm
# ${t('缩略图和预览图需要 Photos 重新生成，必要时可修复图库', 'Photos rebuilds thumbnails and previews. Repair the library if needed.')}
resources/derivatives/
resources/caches/
# ${t('场景和人脸等分析缓存将自动重建', 'Photos rebuilds scene and face analysis caches')}
private/**/caches/
`

function Report({ result }: { result: PhotoFilterResult }) {
  const { t } = useI18n()
  const { verify, dry_run: dry, snapshots, snapshotted } = result
  const skipped = result.errors.some(error => error.startsWith('delete skipped:'))
  const verified = verify.problems.length
    ? t(`发现 ${verify.problems.length} 个问题`, counted(verify.problems.length, 'issue'))
    : t('通过', 'Passed')
  const size = ({ files, bytes }: PhotoFilterResult['kept']) => t(`${files} 个文件`, counted(files, 'file')) + ' · ' + formatBytes(bytes)
  return (
    <>
      <FileDetails title={t('图库位置', 'Library locations')} rows={[
        [t('源图库', 'Source library'), result.source],
        [t('精简副本', 'Filtered copy'), result.dest],
      ]} />
      <FileDetails title={dry ? t('预演结果', 'Dry run results') : t('执行结果', 'Sync results')} rows={[
        [t('计划保留', 'Planned to keep'), size(result.kept)],
        [t('计划排除', 'Planned to exclude'), size(result.excluded)],
        [t('数据库快照', 'Database snapshots'), dry
          ? t(`计划创建 ${snapshots.length} 个`, `${snapshots.length} planned`)
          : t(`已创建 ${snapshotted} / ${snapshots.length} 个`, `${snapshotted} / ${snapshots.length} created`)],
        ...(!dry ? [
          [t('同步文件', 'File sync'), t(`复制 ${result.copied} 个 · 跳过 ${result.skipped} 个`, `${result.copied} copied · ${result.skipped} skipped`)],
          [t('目标清理', 'Destination cleanup'), skipped ? t('扫描不完整，已跳过', 'Skipped due to incomplete scan')
            : t(`已清理 ${result.deleted.length} 项`, `${counted(result.deleted.length, 'item')} removed`)],
        ] as [string, string][] : []),
        [dry ? t('计划校验', 'Plan verification') : t('副本校验', 'Copy verification'), verify.ran
          ? verified + ' · ' + t(`${verify.assets} 个项目，${verify.edited} 个已编辑`, `${counted(verify.assets, 'item')}, ${verify.edited} edited`)
          : t('未完成校验', 'Verification incomplete')],
      ]} />
      <FileErrors title={t('处理错误', 'Processing errors')} items={result.errors} />
      <FileErrors title={t('校验问题', 'Verification issues')} items={verify.problems} />
      <details className="expander" open={dry}>
        <summary>{t(`源图库排除项 · ${result.rules.length} 条规则`, `Source exclusions · ${counted(result.rules.length, 'rule')}`)}</summary>
        <div className="body">
          {result.rules.length ? (
            <table className="table file-rules">
              <thead><tr><th scope="col">{t('规则', 'Rule')}</th><th scope="col">{t('文件数', 'Files')}</th><th scope="col">{t('大小', 'Size')}</th></tr></thead>
              <tbody>
                {result.rules.map(rule => (
                  <tr key={rule.rule}><td>{rule.rule}</td><td>{rule.files}</td><td>{formatBytes(rule.bytes)}</td></tr>
                ))}
              </tbody>
            </table>
          ) : <p className="hint">{t('未设排除规则，将同步所有内容。', 'No exclusions. All files will sync.')}</p>}
          {snapshots.length > 0 && <p className="hint">{t('计划创建快照的数据库', 'Databases to snapshot')} · {snapshots.join(t('、', ', '))}</p>}
        </div>
      </details>
      {result.deleted.length > 0 && (
        <details className="expander">
          <summary>{t(`目标端已清理 ${result.deleted.length} 项`, `Removed ${counted(result.deleted.length, 'item')} from the destination`)}</summary>
          <div className="body"><FileList title={t('已清理路径', 'Removed paths')} paths={result.deleted} /></div>
        </details>
      )}
    </>
  )
}

type Submission = PhotoFilterPayload & { id: string; dryRun: boolean }

export default function PhotosLibraryFilter() {
  const { t, errorText } = useI18n()
  const [source, setSource] = useState('~/Pictures/Photos Library.photoslibrary')
  const [dest, setDest] = useState('')
  // Localize the default comments only until the user edits the rule text.
  const [customRules, setCustomRules] = useState<string | null>(null)
  const defaults = defaultRules(t)
  const rules = customRules ?? defaults
  const [confirm, setConfirm] = useState(false)
  const [submitted, setSubmitted] = useState<Submission | null>(null)
  const { start, snapshot, running, error, newTask } = useToolJob<PhotoFilterResult>('/tools/photos-library-filter')
  const result = snapshot?.result
  const task = submitted?.id === snapshot?.id ? submitted : null
  const ready = source.trim() !== '' && dest.trim() !== '' && source.trim() !== dest.trim()
  const activeRules = rules.split('\n').filter(line => line.trim() && !line.trim().startsWith('#')).length
  const progress = snapshot && fileProgress(snapshot, t)
  const preview = progress?.status === 'done' && result?.dry_run && task
  const reviewTitle = t('预演通过 · 等你确认', 'Dry run passed · awaiting confirmation')

  useToolActivity(preview && !running ? 'waiting' : null, reviewTitle, result?.dest)

  async function previewLibrary() {
    setConfirm(false)
    const payload = { source, dest, rules }
    const id = await start(() => api.photofilterDryRun(payload))
    if (id) setSubmitted({ ...payload, id, dryRun: true })
  }

  async function writeLibrary() {
    // The restored report has no exclusion text. Never substitute the form's defaults.
    if (!preview || !result || !confirm || running) return
    setConfirm(false)
    const payload = { source: result.source, dest: result.dest, rules: preview.rules }
    const id = await start(() => api.photofilterRun(payload))
    if (id) setSubmitted({ ...payload, id, dryRun: false })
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
          <ProgressPanel status="running" title={preview ? t('正在提交写入任务', 'Starting sync') : t('正在提交预演任务', 'Starting dry run')} />
        ) : snapshot && progress ? (
          <JobPanel
            snapshot={snapshot}
            {...progress}
            {...(preview ? { status: 'waiting', title: reviewTitle, steps: drySteps(t), step: 2 } as const : {})}
            stopHint={(task?.dryRun ?? snapshot.progress?.phase.startsWith('dry-'))
              ? t('预演会中断，不写入目标图库。', 'Stopping the dry run leaves the destination unchanged.')
              : t('已经写入或清理的内容不会自动还原。请重新预演后同步并校验。', 'Writes and deletions will remain in effect. Repeat the dry run, sync and verify the copy.')}
            actions={!running && !result?.dry_run && <Button size="sm" onClick={edit}>{t('新建任务', 'New task')}</Button>}
          >
            {snapshot.sync === 'lost' && task && !task.dryRun && (
              <p className="note warn">{t('目标图库可能已有部分文件写入或删除。请先核对副本，再重新预演。',
                'Some files may have been copied or deleted. Check the destination library before starting another dry run.')}</p>
            )}
            {task && (running || snapshot.sync === 'lost') && (
              <FileDetails title={t('图库位置', 'Library locations')} rows={[[t('源图库', 'Source library'), task.source], [t('精简副本', 'Filtered copy'), task.dest]]} />
            )}
            {result && <Report result={result} />}
            {preview ? (
              <>
                <p className="note warn">{t('写入时会重新扫描源图库，清理目标端计划外的内容。预演未统计将被清理的目标文件。',
                  'Sync scans the source again and removes extra files from the destination. The dry run does not list those deletions.')}</p>
                <label className="check">
                  <input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} />
                  {t('我已核对源图库和目标路径，允许写入副本并删除目标端多余的内容。',
                    'I checked both library paths and approve writing the copy and deleting extra files at the destination.')}
                </label>
                <div className="row file-actions">
                  <Button variant="primary" disabled={!confirm} onClick={writeLibrary}>{t('确认写入副本', 'Confirm and sync')}</Button>
                  <Button onClick={edit}>{t('调整规则', 'Edit rules')}</Button>
                </div>
              </>
            ) : result?.dry_run && (
              <div className="row file-actions">
                <Button onClick={edit}>{t('重新设置预演', 'Set up another dry run')}</Button>
                <span className="file-message">{progress.status === 'partial'
                  ? t('请修正预演发现的问题，校验通过后再写入。', 'Resolve the issues and verify the plan before syncing.')
                  : t('请重新核对排除规则并完成预演后再写入。', 'Review exclusions and complete a dry run before syncing.')}</span>
              </div>
            )}
          </JobPanel>
        ) : (
          <>
            <div className="file-pair">
              <FolderField label={t('源图库（只读）', 'Source library (read-only)')} value={source} onChange={setSource} placeholder="~/Pictures/Photos Library.photoslibrary" startDir="~/Pictures" packages />
              <FolderField label={t('目标图库', 'Destination library')} value={dest} onChange={setDest} placeholder={t('~/Pictures/旅行副本.photoslibrary', '~/Pictures/Travel Copy.photoslibrary')} startDir="~/Pictures" packages />
            </div>
            <p className="file-message">{t('目标图库须位于源图库之外，名称以 .photoslibrary 结尾。如目标不存在，写入时会创建。',
              'Choose a destination outside the source library with a name ending in .photoslibrary. Sync creates it if needed.')}</p>
            <details className="expander">
              <summary>{t(`排除规则 · ${activeRules} 条`, `Exclusion rules · ${activeRules}`)}{customRules !== null && t(' · 已修改', ' · edited')}</summary>
              <div className="body">
                <textarea aria-label={t('排除规则', 'Exclusion rules')} className="control" rows={14} value={rules}
                  onChange={e => setCustomRules(e.target.value === defaults ? null : e.target.value)} spellCheck={false} wrap="off" />
                <p className="hint">{t('每行一条。末尾 / 排除整个目录，开头 / 从根目录匹配，* 和 ? 匹配单层，** 可跨层，# 表示注释。',
                  'One rule per line. A trailing / excludes a folder. A leading / matches from the root. Use * and ? within one level, ** across levels, and # for comments.')}</p>
              </div>
            </details>
            <div className="row">
              <Button variant="primary" onClick={previewLibrary} disabled={!ready}>{t('开始预演', 'Start dry run')}</Button>
              <span className="file-message">{t('预演只制定并校验计划，确认写入后才会更改目标图库。', 'A dry run checks the plan. The destination changes only after you confirm.')}</span>
            </div>
          </>
        )}
        {error && <div className="note error" role="alert">{errorText(error)}</div>}
      </div>
    </div>
  )
}
