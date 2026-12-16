import { useState, type CSSProperties } from 'react'
import { ApiError, api } from '../api'
import { useToolJob } from '../jobs'
import { useToolActivity, useToolBusy } from '../toolHost'
import { DEP_STEPS, fileProgress } from '../fileProgress'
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

function BumpTable({ bumps, compact = false }: { bumps: Bump[]; compact?: boolean }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">依赖或解释器</th>
            <th scope="col">版本变化</th>
            {!compact && <th scope="col">所在分组</th>}
          </tr>
        </thead>
        <tbody>
          {bumps.map((b) => (
            <tr key={`${b.table}:${b.name}`}>
              <td>
                {b.name}
                {b.major && (
                  <span style={{ color: 'var(--red-text)', fontWeight: 700, marginLeft: 6 }}>
                    主版本
                  </span>
                )}
                {compact && <small className="dep-apply-section">{b.table}</small>}
              </td>
              <td style={change}>{b.old} → {b.new}</td>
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
  details: ScanTarget[]
  current: ScanTarget[]
}

function groupProjects(root: string, targets: (ScanTarget & { written?: number })[]): ProjectScan[] {
  const projects = new Map<string, ProjectScan>()
  const fallback = { root, name: root.split('/').filter(Boolean).at(-1) ?? root }
  for (const target of targets) {
    const { root, name } = target.project ?? fallback
    let project = projects.get(root)
    if (!project) {
      project = { root, name, updates: 0, errors: 0, details: [], current: [] }
      projects.set(root, project)
    }
    const updates = target.written ?? target.bumps.length
    project.updates += updates
    if (target.error) project.errors++
    const files = target.error || updates > 0 ? project.details : project.current
    files.push(target)
  }
  return [...projects.values()].sort((a, b) => Number(b.details.length > 0) - Number(a.details.length > 0))
}

function CurrentTargets({ targets, showStatus }: { targets: ScanTarget[]; showStatus: boolean }) {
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
      {showStatus && <strong>已是最新</strong>}
      <ul role="list">
        {[...directories].map(([directory, files]) => (
          <li key={directory}>
            <strong>{directory || '根目录'}</strong>
            {files.map(({ name, kind }) => (
              <span key={name}>{name} <small>{kind}</small></span>
            ))}
          </li>
        ))}
      </ul>
    </div>
  )
}

function ProjectResult({ project, applied = false }: { project: ProjectScan; applied?: boolean }) {
  const files = project.details.length + project.current.length
  return (
    <details className="expander dep-project" open={project.details.length > 0}>
      <summary>
        <strong className="dep-project-name" title={project.root}>{project.name}</strong>
        <span className="dep-project-counts">
          <span>{files} 份清单</span>
          {project.updates > 0 && <span>{applied ? '已应用' : '待更新'} {project.updates} 项</span>}
          {project.errors > 0 && <span className="dep-project-errors">{project.errors} 处异常</span>}
          {project.details.length === 0 && <span className="dep-project-current">已是最新</span>}
        </span>
      </summary>
      <div className="body">
        {project.details.map((target) => (
          <div className="dep-project-target" key={target.rel}>
            <strong style={change}>{target.project_rel ?? target.rel}</strong>
            <span style={badge}>{target.kind}</span>
            {target.error && <div className="note error">{target.error}</div>}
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


function ApplyReport({ result, scan }: { result: DepApplyResult; scan: DepScanResult }) {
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
          <summary>需要处理 · {attention.length} 份清单</summary>
          <div className="body">
            <ul className="dep-apply-items" role="list">
              {attention.map(target => (
                <li key={target.rel}>
                  <strong>{target.rel}</strong>
                  <p className="dep-apply-error">{target.error}</p>
                </li>
              ))}
            </ul>
          </div>
        </details>
      )}
      {result.commits.length > 0 && (
        <details className="expander" open>
          <summary>Git 提交 · {result.commits.length} 条</summary>
          <div className="body">
            <ul className="dep-apply-items" role="list">
              {result.commits.map((commit, index) => (
                <li key={`${commit.sha}:${index}`}>
                  {commit.sha && <strong><code>{commit.sha}</code></strong>}
                  <p>{commit.files.join('、')}</p>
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

function applySummary(result: DepApplyResult) {
  const errors = result.results.filter(target => target.error)
  const rolledBack = errors.some(target => target.error?.endsWith('(rolled back)'))
  const status = errors.length ? result.written_total ? 'partial' : 'failed' : 'done'
  const title = `已应用 ${result.written_total} 项更新` + (errors.length ? `，${errors.length} 份清单异常` : '')
  const detail = rolledBack ? 'Git 提交失败，已提交的内容保留，未提交的改动已回滚。'
    : result.commits.length ? `已生成 ${result.commits.length} 条 Git 提交。`
    : result.written_total ? '更改已写入工作区，未创建 Git 提交。' : '请检查本次处理结果。'
  return { status, title, detail } as const
}

export default function DepUpgrade() {
  const [commitAfter, setCommitAfter] = useState(true)
  const [commitMessage, setCommitMessage] = useState(DEFAULT_COMMIT_MESSAGE)
  const [applying, setApplying] = useState(false)
  const [appliedScan, setAppliedScan] = useState<{ scan: DepScanResult; result: DepApplyResult } | null>(null)
  const [applyError, setApplyError] = useState<{ message: string; stale: boolean } | null>(null)
  const [typedFolder, setTypedFolder] = useState<string | null>(null)
  const [submitted, setSubmitted] = useState<{ id: string; folder: string } | null>(null)
  const { start, snapshot, running, error, newTask } = useToolJob<DepScanResult>('/tools/dep-upgrade')
  const scan = appliedScan?.scan ?? (snapshot?.state === 'done' ? snapshot.result : null)
  const folder = typedFolder ?? scan?.root ?? ''
  const applied = appliedScan?.result
  const summary = applied && applySummary(applied)
  const stale = applyError?.stale || (!applied && scan && folder !== scan.root
    && !(submitted?.id === snapshot?.id && folder === submitted?.folder))
  const canApply = Boolean(scan?.total_bumps && !stale && !running && !applying && !applied)
  const title = applying ? '正在应用更新' : summary?.title ?? (stale ? '需要重新扫描' : '应用失败')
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
      const result = await api.depsApply(folder, commitAfter, commitMessage, snapshot.id)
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
        应用后自动提交 Git 变更
      </label>
      {commitAfter && (
        <div className="field">
          <label htmlFor="dep-commit-message">提交信息</label>
          <input
            id="dep-commit-message"
            className="control"
            value={commitMessage}
            onChange={e => setCommitMessage(e.target.value)}
            placeholder={DEFAULT_COMMIT_MESSAGE}
            spellCheck={false}
          />
          <p className="hint">每个仓库各自提交。留空将采用默认提交信息。</p>
        </div>
      )}
    </div>
  )
  const restart = <Button size="sm" onClick={reset}>{scan && !applied ? '返回设置' : '新建任务'}</Button>

  return (
    <div>
      <ToolHeader slug="dep-upgrade" />
      <div className="file-workspace">
        {running && !snapshot ? (
          <ProgressPanel status="running" title="正在查找项目清单" steps={DEP_STEPS} step={0} detail={folder} />
        ) : applying ? (
          <ProgressPanel
            status="running" title={title}
            detail={commitAfter ? '写入变更并逐仓库提交，请保持窗口开启。' : '正在写入全部变更，不会自动提交。'}
            steps={DEP_STEPS} step={2}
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
              {...fileProgress(snapshot)}
              stopHint="停止后不会返回部分结果。已刷新的 pnpm 锁文件可能保留。"
              actions={!running && restart}
            />
            {stale ? (
              <div className="note warn">扫描结果已过期或目录已更改，请返回设置重新扫描。</div>
            ) : scan && (
              <>
                <p className="file-message">项目目录 · {scan.root}</p>
                <div>
                  {groupProjects(scan.root, scan.targets).map(project => (
                    <ProjectResult key={project.root} project={project} />
                  ))}
                </div>
                {scan.total_bumps > 0 && <>
                  <p className="file-message">请确认主版本更新的兼容性。更新 Python 版本后，需要用版本管理器安装对应版本。</p>
                  {options}
                  <div className="row">
                    <Button variant="primary" onClick={runApply} disabled={!canApply}>
                      应用 {scan.total_bumps} 项更新{commitAfter && '并提交'}
                    </Button>
                  </div>
                </>}
              </>
            )}
            {applyError && <div className="note error" role="alert">{applyError.message}</div>}
          </>
        ) : (
          <>
            <FolderField label="项目目录" value={folder} onChange={setTypedFolder} placeholder="~/Projects" startDir={folder} />
            <p className="file-message">扫描 uv、pnpm 和 .python-version 中的精确版本。扫描会刷新 pnpm 锁文件，uv 锁文件仅在应用更新时写入。</p>
            {options}
            <div className="row">
              <Button variant="primary" onClick={runScan} loading={running} disabled={!folder.trim() || running}>扫描依赖</Button>
            </div>
          </>
        )}
        {error && <div className="note error" role="alert">{error}</div>}
      </div>
    </div>
  )
}
