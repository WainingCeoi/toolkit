import { useState, type CSSProperties } from 'react'
import { ApiError, api } from '../api'
import { counted, useI18n, type Translate } from '../i18n'
import { useToolJob } from '../jobs'
import { useToolActivity, useToolBusy } from '../toolHost'
import { depSteps, fileProgress } from '../fileProgress'
import FolderField from '../components/FolderField'
import JobPanel from '../components/JobPanel'
import ProgressPanel from '../components/ProgressPanel'
import Button from '../components/Button'
import ToolHeader from '../components/ToolHeader'
import type { Bump, DepApplyResult, DepScanResult, ScanTarget } from '../types/api'
import '../components/file-report.css'

// Mirrors depsync.COMMIT_SUBJECT; keep them in sync.
const DEFAULT_COMMIT_MESSAGE = 'chore(deps): update dependencies'

const mono: CSSProperties = { font: '11px var(--mono)', color: 'var(--faint)' }
const change: CSSProperties = { font: '12px var(--mono)' }
const badge: CSSProperties = {
  fontSize: 10,
  textTransform: 'uppercase',
  padding: '1px 6px',
  borderRadius: 4,
  border: '1px solid var(--edge)',
  color: 'var(--muted)',
  marginLeft: 8,
}

function versionLabel(version: string, sha?: string | null) {
  return sha ? <span title={sha}>{version} <small>({sha.slice(0, 8)})</small></span> : version
}

function BumpTable({ bumps, compact = false }: { bumps: Bump[]; compact?: boolean }) {
  const { t } = useI18n()
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">{t('依赖或工具', 'Dependency or tool')}</th>
            <th scope="col">{t('版本变化', 'Version change')}</th>
            {!compact && <th scope="col">{t('位置', 'Location')}</th>}
          </tr>
        </thead>
        <tbody>
          {bumps.map((b) => (
            <tr key={`${b.table}:${b.name}`}>
              <td>
                {b.name}
                {b.major && (
                  <span style={{ color: 'var(--red-text)', fontWeight: 700, marginLeft: 6 }}>
                    {t('主版本', 'Major')}
                  </span>
                )}
                {compact && <small className="dep-apply-section">{b.table}</small>}
              </td>
              <td style={change}>{versionLabel(b.old, b.old_sha)} → {versionLabel(b.new, b.new_sha)}</td>
              {!compact && <td style={mono}>{b.table}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

interface ProjectScan {
  root: string
  name: string
  updates: number
  errors: number
  skipped: number
  details: ScanTarget[]
  current: ScanTarget[]
}

function groupProjects(root: string, targets: (ScanTarget & { written?: number })[]): ProjectScan[] {
  const projects = new Map<string, ProjectScan>()
  const nameCounts = new Map<string, number>()
  const fallback = { root, name: root.split('/').filter(Boolean).at(-1) ?? root }
  for (const target of targets) {
    const { root, name } = target.project ?? fallback
    let project = projects.get(root)
    if (!project) {
      project = { root, name, updates: 0, errors: 0, skipped: 0, details: [], current: [] }
      projects.set(root, project)
      nameCounts.set(name, (nameCounts.get(name) ?? 0) + 1)
    }
    const updates = target.written ?? target.bumps.length
    project.updates += updates
    if (target.error) project.errors++
    project.skipped += target.warnings?.length ?? 0
    const files = target.error || target.warnings?.length || updates > 0 ? project.details : project.current
    files.push(target)
  }
  for (const project of projects.values()) {
    if (nameCounts.get(project.name)! > 1) project.name = project.root
  }
  return [...projects.values()].sort((a, b) => Number(b.details.length > 0) - Number(a.details.length > 0))
}

function CurrentTargets({ targets, showStatus }: { targets: ScanTarget[]; showStatus: boolean }) {
  const { t } = useI18n()
  const directories = new Map<string, { name: string; kind: string }[]>()
  for (const target of targets) {
    const relative = target.project_rel ?? target.rel
    const slash = relative.lastIndexOf('/')
    const directory = slash < 0 ? '' : relative.slice(0, slash + 1)
    const file = { name: relative.slice(slash + 1), kind: target.kind }
    const files = directories.get(directory)
    if (files) files.push(file)
    else directories.set(directory, [file])
  }

  return (
    <div className="dep-current-targets">
      {showStatus && <strong>{t('已是最新', 'Up to date')}</strong>}
      <ul role="list">
        {[...directories].map(([directory, files]) => (
          <li key={directory}>
            <strong>{directory || t('根目录', 'Root')}</strong>
            {files.map(({ name, kind }) => (
              <span key={name}>{name} <small>{kind}</small></span>
            ))}
          </li>
        ))}
      </ul>
    </div>
  )
}

function ProjectResult({ project, applied = false, choosing = false }: {
  project: ProjectScan
  applied?: boolean
  choosing?: boolean
}) {
  const { t, errorText } = useI18n()
  const files = project.details.length + project.current.length
  return (
    <details className="expander dep-project" open={project.errors > 0 || (!choosing && project.details.length > 0)}>
      <summary>
        <strong className="dep-project-name" title={project.root}>{project.name}</strong>
        <span className="dep-project-counts">
          <span>{t(`${files} 份清单`, counted(files, 'manifest'))}</span>
          {project.updates > 0 && <span className="dep-project-updates">{applied
            ? t(`已应用 ${project.updates} 项`, `${project.updates} applied`)
            : t(`待更新 ${project.updates} 项`, counted(project.updates, 'update'))}</span>}
          {project.errors > 0 && <span className="dep-project-errors">{t(`${project.errors} 处异常`, counted(project.errors, 'error'))}</span>}
          {project.skipped > 0 && <span className="status-partial">{t(`已跳过 ${project.skipped} 项`, `${project.skipped} skipped`)}</span>}
          {project.details.length === 0 && <span className="dep-project-current">{t('已是最新', 'Up to date')}</span>}
        </span>
      </summary>
      <div className="body">
        {project.details.map((target) => (
          <div className="dep-project-target" key={target.rel}>
            <strong style={change}>{target.project_rel ?? target.rel}</strong>
            <span style={badge}>{target.kind}</span>
            {target.error && <div className="note error">{errorText(target.error)}</div>}
            {!!target.warnings?.length && (
              <div className="note warn">
                <strong>{t('以下版本已跳过，请手动检查', 'Skipped versions to check manually')}</strong>
                {target.warnings.map(warning => <div key={warning}>{errorText(warning)}</div>)}
              </div>
            )}
            {!target.error && target.bumps.length > 0 && <BumpTable bumps={target.bumps} compact={applied} />}
          </div>
        ))}
        {project.current.length > 0 && (
          <CurrentTargets targets={project.current} showStatus={project.details.length > 0} />
        )}
      </div>
    </details>
  )
}

function ProjectChoices({ projects, available, selected, updates, onChange }: {
  projects: ProjectScan[]
  available: ProjectScan[]
  selected: Set<string>
  updates: number
  onChange: (roots: Set<string>) => void
}) {
  const { t } = useI18n()
  const all = selected.size === available.length
  function toggle(root: string, checked: boolean) {
    const next = new Set(selected)
    if (checked) next.add(root)
    else next.delete(root)
    onChange(next)
  }

  return (
    <div className="dep-choices">
      <div className="row space-between dep-select-all">
        <label className="check">
          <input
            type="checkbox"
            checked={all}
            ref={input => { if (input) input.indeterminate = selected.size > 0 && !all }}
            onChange={e => onChange(new Set(e.target.checked ? available.map(p => p.root) : []))}
          />
          {t('全选可升级项目', 'Select all projects with updates')}
        </label>
        <span aria-live="polite" aria-atomic="true">
          {t(`已选 ${selected.size} / ${available.length} 个项目`, `${selected.size} of ${available.length} projects selected`)}
          {' · '}<strong>{t(`${updates} 项更新`, counted(updates, 'update'))}</strong>
        </span>
      </div>
      {projects.map(project => (
        <div key={project.root} className="dep-choice">
          {project.updates > 0 && (
            <label className="check">
              <input
                type="checkbox"
                aria-label={t(`选择 ${project.name}`, `Select ${project.name}`)}
                checked={selected.has(project.root)}
                onChange={e => toggle(project.root, e.target.checked)}
              />
            </label>
          )}
          <ProjectResult project={project} choosing />
        </div>
      ))}
    </div>
  )
}

function ApplyReport({ result, scan }: { result: DepApplyResult; scan: DepScanResult }) {
  const { t, errorText } = useI18n()
  const scannedFiles = new Map(scan.targets.map(target => [target.rel, target]))
  const applied = result.results.flatMap(target => {
    if (target.written <= 0 || target.error) return []
    const scanned = scannedFiles.get(target.rel)
    return [{ ...target, project: scanned?.project, project_rel: scanned?.project_rel }]
  })
  const attention = result.results.filter(target => target.error)
  return (
    <>
      {attention.length > 0 && (
        <details className="expander dep-apply-attention" open>
          <summary>{t(`需要处理 · ${attention.length} 份清单`, `Needs attention · ${counted(attention.length, 'manifest')}`)}</summary>
          <div className="body">
            <ul className="dep-apply-items" role="list">
              {attention.map(target => (
                <li key={target.rel}>
                  <strong>{target.rel}</strong>
                  <p className="dep-apply-error">{target.error && errorText(target.error)}</p>
                </li>
              ))}
            </ul>
          </div>
        </details>
      )}
      {result.commits.length > 0 && (
        <details className="expander" open>
          <summary>{t(`Git 提交 · ${result.commits.length} 条`, `Git commits · ${result.commits.length}`)}</summary>
          <div className="body">
            <ul className="dep-apply-items" role="list">
              {result.commits.map((commit, index) => (
                <li key={`${commit.sha}:${index}`}>
                  {commit.sha && <strong><code>{commit.sha}</code></strong>}
                  <p>{commit.files.join(t('、', ', '))}</p>
                </li>
              ))}
            </ul>
          </div>
        </details>
      )}
      {groupProjects(scan.root, applied).map(project => (
        <ProjectResult key={project.root} project={project} applied />
      ))}
    </>
  )
}

function applySummary(result: DepApplyResult, t: Translate) {
  const errors = result.results.filter(target => target.error)
  const rolledBack = errors.some(target => target.error?.endsWith('(rolled back)'))
  const status = errors.length ? result.written_total ? 'partial' : 'failed' : 'done'
  const title = t(`已应用 ${result.written_total} 项更新`, `Applied ${counted(result.written_total, 'update')}`)
    + (errors.length ? t(`，${errors.length} 份清单异常`, ` · errors in ${counted(errors.length, 'manifest')}`) : '')
  const detail = rolledBack ? t('Git 提交失败，已提交的内容保留，未提交的改动已回滚。', 'Git commit failed. Existing commits remain. Uncommitted changes were rolled back.')
    : result.commits.length ? t(`已生成 ${result.commits.length} 条 Git 提交。`, `Created ${counted(result.commits.length, 'Git commit')}.`)
    : result.written_total ? t('更改已写入工作区，未创建 Git 提交。', 'Changes saved to the working tree without a Git commit.')
    : t('请检查本次处理结果。', 'Review the results below.')
  return { status, title, detail } as const
}

export default function DepUpgrade() {
  const { t, errorText } = useI18n()
  const [commitAfter, setCommitAfter] = useState(true)
  const [commitMessage, setCommitMessage] = useState(DEFAULT_COMMIT_MESSAGE)
  const [applying, setApplying] = useState(false)
  const [appliedScan, setAppliedScan] = useState<{ scan: DepScanResult; result: DepApplyResult } | null>(null)
  const [applyError, setApplyError] = useState<{ message: string; stale: boolean } | null>(null)
  const [typedFolder, setTypedFolder] = useState<string | null>(null)
  const [submitted, setSubmitted] = useState<{ id: string; folder: string } | null>(null)
  const [selection, setSelection] = useState<{ id: string; roots: Set<string> } | null>(null)
  const { start, snapshot, running, error, newTask } = useToolJob<DepScanResult>('/tools/dep-upgrade')
  const scan = appliedScan?.scan ?? (snapshot?.state === 'done' ? snapshot.result : null)
  const folder = typedFolder ?? scan?.root ?? ''
  const applied = appliedScan?.result
  const summary = applied && applySummary(applied, t)
  const stale = applyError?.stale || (!applied && scan && folder !== scan.root
    && !(submitted?.id === snapshot?.id && folder === submitted?.folder))
  const projects = scan ? groupProjects(scan.root, scan.targets) : []
  const available = projects.filter(project => project.updates > 0)
  const choosing = available.length > 1
  const selected = selection && selection.id === snapshot?.id ? selection.roots : new Set<string>()
  const chosen = choosing ? available.filter(project => selected.has(project.root)) : available
  const updates = chosen.reduce((sum, project) => sum + project.updates, 0)
  const canApply = updates > 0 && !stale && !running && !applying && !applied
  const title = applying ? t('正在应用更新', 'Applying updates') : summary?.title ?? (stale ? t('需要重新扫描', 'Scan again') : t('应用失败', 'Could not apply updates'))
  useToolBusy(applying)
  useToolActivity(applying ? 'running' : summary?.status ?? (applyError || stale ? 'failed' : null), title, folder)

  async function runScan() {
    const id = await start(() => api.depsScan(folder))
    if (id) setSubmitted({ id, folder })
  }

  async function runApply() {
    if (!snapshot || !scan || !canApply) return
    setApplying(true)
    setApplyError(null)
    try {
      const result = await api.depsApply(folder, commitAfter, commitMessage, snapshot.id, chosen.map(p => p.root))
      setAppliedScan({ scan, result })
      // Retire the consumed scan so reload cannot offer to apply it again.
      newTask()
    } catch (err) {
      setApplyError({
        message: (err as Error).message,
        stale: err instanceof ApiError && err.status === 409 && !err.message.includes('already running'),
      })
    } finally {
      setApplying(false)
    }
  }

  function reset() {
    setTypedFolder(folder)
    setApplyError(null)
    setAppliedScan(null)
    newTask()
  }

  const options = (
    <div>
      <label className="check">
        <input type="checkbox" checked={commitAfter} onChange={e => setCommitAfter(e.target.checked)} />
        {t('应用后自动提交 Git 变更', 'Commit changes to Git after applying updates')}
      </label>
      {commitAfter && (
        <div className={choosing ? 'field dep-commit-field' : 'field'}>
          <label htmlFor="dep-commit-message">{t('提交信息', 'Commit message')}</label>
          <input
            id="dep-commit-message"
            className="control"
            value={commitMessage}
            onChange={e => setCommitMessage(e.target.value)}
            placeholder={DEFAULT_COMMIT_MESSAGE}
            spellCheck={false}
          />
          {!choosing && <p className="hint">{t('每个仓库各自提交。留空将采用默认提交信息。', 'Toolkit commits each repository separately. Leave blank to use the default message.')}</p>}
        </div>
      )}
    </div>
  )
  const restart = <Button size="sm" onClick={reset}>{scan && !applied ? t('返回设置', 'Back to settings') : t('新建任务', 'New task')}</Button>

  return (
    <div>
      <ToolHeader slug="dep-upgrade" />
      <div className="file-workspace">
        {running && !snapshot ? (
          <ProgressPanel status="running" title={t('正在查找项目清单', 'Looking for project manifests')} steps={depSteps(t)} step={0} detail={folder} />
        ) : applying ? (
          <ProgressPanel
            status="running" title={title}
            detail={commitAfter ? t('写入变更并逐仓库提交，请保持窗口开启。', 'Writing changes and committing each repository. Keep this window open.')
              : t('正在写入变更，不会自动提交。', 'Writing changes without committing.')}
            steps={depSteps(t)} step={2}
          />
        ) : applied && scan && summary ? (
          <>
            <ProgressPanel {...summary} actions={restart} />
            <ApplyReport result={applied} scan={scan} />
          </>
        ) : snapshot ? (
          <>
            <JobPanel
              snapshot={snapshot}
              {...fileProgress(snapshot, t)}
              stopHint={t('停止后不会返回部分结果。已刷新的 pnpm 锁文件可能保留。', 'Stopping discards partial results. Changes to pnpm lockfiles may remain.')}
              actions={!running && restart}
            />
            {stale ? (
              <div className="note warn">{t('扫描结果已过期或目录已更改，请返回设置重新扫描。', 'The scan expired or the folder changed. Go back to settings and scan again.')}</div>
            ) : scan && (
              <>
                <p className="file-message">{t('项目目录', 'Project folder')} · {scan.root}</p>
                {choosing ? (
                  <ProjectChoices
                    key={snapshot.id}
                    projects={projects}
                    available={available}
                    selected={selected}
                    updates={updates}
                    onChange={roots => {
                      setSelection({ id: snapshot.id, roots })
                      setApplyError(null)
                    }}
                  />
                ) : (
                  <div>{projects.map(project => <ProjectResult key={project.root} project={project} />)}</div>
                )}
                {scan.total_bumps > 0 && <>
                  <p className="file-message">{t('请确认主版本更新的兼容性。更新 Python 或 Bun 版本文件后，请在本机安装对应版本。',
                    'Check major updates for compatibility. If a Python or Bun version file changes, install the matching version locally.')}</p>
                  {options}
                  <div className="row">
                    <Button variant="primary" onClick={runApply} disabled={!canApply}>
                      {updates ? t(`应用 ${updates} 项更新`, `Apply ${counted(updates, 'update')}`) : t('应用更新', 'Apply updates')}
                      {commitAfter && t('并提交', ' and commit')}
                    </Button>
                    {choosing && <span className="file-message">
                      {!updates ? t('请至少选择一个项目', 'Select at least one project')
                        : commitAfter ? t('仅升级所选项目，按仓库分别提交。', 'Update selected projects and commit each repository separately.')
                        : t('仅升级所选项目，不提交 Git 变更。', 'Update selected projects without committing.')}
                    </span>}
                  </div>
                </>}
              </>
            )}
            {applyError && <div className="note error" role="alert">{errorText(applyError.message)}</div>}
          </>
        ) : (
          <>
            <FolderField label={t('项目目录', 'Project folder')} value={folder} onChange={setTypedFolder} placeholder="~/Projects" startDir={folder} />
            <p className="file-message">{t('检查 uv、Bun、pnpm 依赖和 .python-version、.bun-version 文件，同时检查 GitHub Actions 工作流中的 Action 和工具版本。扫描会刷新 pnpm 锁文件，其余变更在应用时写入。',
              'Check uv, Bun and pnpm dependencies, .python-version and .bun-version files, and versions of actions and tools in GitHub Actions workflows. Scanning refreshes pnpm lockfiles. All other files change only when you apply updates.')}</p>
            {options}
            <div className="row">
              <Button variant="primary" onClick={runScan} loading={running} disabled={!folder.trim() || running}>{t('扫描依赖', 'Scan dependencies')}</Button>
            </div>
          </>
        )}
        {error && <div className="note error" role="alert">{errorText(error)}</div>}
      </div>
    </div>
  )
}
