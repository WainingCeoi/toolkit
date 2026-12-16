import { useState } from 'react'
import { Link } from 'react-router'
import { TOOL_DETAILS, TOOL_GROUPS, toolPath, type EnabledTool, type ToolGroup } from './tools'
import { activeTask, type Task } from './tasks'
import Icon from './components/Icon'
import ToolIcon from './components/ToolIcon'
import RemuxStrip from './components/RemuxStrip'
import DocumentStrip from './components/DocumentStrip'
import { Meter, StatusIcon } from './components/ProgressPanel'
import EmptyState from './components/EmptyState'

const shortcuts = ['remux', 'doc-to-markdown', 'file-gatherer', 'cache-purge']

function TaskList({ tasks, empty }: { tasks: Task[]; empty: string }) {
  if (!tasks.length) {
    return <EmptyState icon="activity" title={empty}><Link to="/library">前往工具库，开始新任务</Link></EmptyState>
  }
  return (
    <section className="task-list" aria-label="任务列表">
      {tasks.map(({ slug, title, subject, status, job, progress }) => {
        const name = TOOL_DETAILS[slug].title
        const action = status === 'running' ? '查看进度' : status === 'waiting' ? '继续操作' : '查看结果'
        return (
          <Link className="task-row" key={slug} to={toolPath(slug)}>
            <span className="tool-identity">
              <ToolIcon slug={slug} />
              <span><strong title={subject}>{subject || name}</strong>{subject && <small>{name}</small>}</span>
            </span>
            <span className="task-overview">
              <span><StatusIcon status={status} />{title}</span>
              {job && slug === 'remux' && status === 'running' && <RemuxStrip items={job.items} />}
              {job && (slug === 'doc-to-pdf' || slug === 'doc-to-markdown') && <DocumentStrip job={job} />}
              {progress && status === 'running' && <Meter label={title} {...progress} />}
            </span>
            <span className={'task-action' + (status === 'waiting' ? ' needs-action' : '')}>{action}<Icon name="chevron" size={14} /></span>
          </Link>
        )
      })}
    </section>
  )
}

export function TaskCenter({ tasks }: { tasks: Task[] }) {
  const [filter, setFilter] = useState(0)
  const sets = [tasks, tasks.filter(t => t.status === 'running'), tasks.filter(t => t.status === 'waiting'), tasks.filter(t => !activeTask(t))]
  return (
    <>
      <header className="page-head"><h1>任务中心</h1></header>
      <div className="row space-between">
        <div className="filter-group" role="group" aria-label="按状态筛选">
          {['全部', '进行中', '等你操作', '已结束'].map((name, i) =>
            <button key={name} aria-pressed={filter === i} onClick={() => setFilter(i)}>{name} {sets[i].length}</button>
          )}
        </div>
        <Link className="btn sm" to="/library"><Icon name="plus" size={15} />新建任务</Link>
      </div>
      <TaskList tasks={sets[filter]} empty="当前没有这类任务" />
      <p className="hint">这里显示每个工具的最近一次任务。切换工具时任务会继续，请保持 Toolkit 窗口和服务开启。</p>
    </>
  )
}

export function Library({ tools }: { tools: EnabledTool[] }) {
  const [group, setGroup] = useState<ToolGroup | '全部'>('全部')
  const options = ['全部', ...TOOL_GROUPS.filter(g => tools.some(t => t.group === g))] as const
  return (
    <>
      <header className="page-head"><h1>工具库</h1></header>
      <div className="filter-group" role="group" aria-label="工具分类">
        {options.map(g => (
          <button key={g} aria-pressed={g === group} onClick={() => setGroup(g)}>
            {g === '全部' ? '全部 ' + tools.length : g}
          </button>
        ))}
      </div>
      <div className="library-grid">
        {tools.filter(t => group === '全部' || t.group === group).map(tool => (
          <Link key={tool.slug} to={toolPath(tool.slug)} className="tool-identity">
            <ToolIcon slug={tool.slug} />
            <span><strong>{tool.title}</strong><small>{tool.description}</small></span>
            <Icon name="chevron" size={15} />
          </Link>
        ))}
      </div>
    </>
  )
}

export default function Home({ tools, tasks }: { tools: EnabledTool[]; tasks: Task[] }) {
  const ordered = [...tools].sort((a, b) =>
    (shortcuts.indexOf(a.slug) < 0 ? 4 : shortcuts.indexOf(a.slug)) -
    (shortcuts.indexOf(b.slug) < 0 ? 4 : shortcuts.indexOf(b.slug)))
  const recent = [...tasks].sort((a, b) => Number(activeTask(b)) - Number(activeTask(a))).slice(0, 4)
  return (
    <>
      <header className="page-head"><h1>工作台</h1></header>
      <section className="shortcuts" aria-label="常用工具">
        {ordered.slice(0, 4).map(tool => (
          <Link key={tool.slug} to={toolPath(tool.slug)}>
            <ToolIcon slug={tool.slug} />{tool.title}
          </Link>
        ))}
      </section>
      <div className="row space-between recent-head">
        <h2>最近任务</h2>
        <Link to="/jobs" className="quiet-link">查看全部 <Icon name="chevron" size={14} /></Link>
      </div>
      <TaskList tasks={recent} empty="还没有任务" />
    </>
  )
}
