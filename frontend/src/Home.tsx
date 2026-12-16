import { useState } from 'react'
import { Link } from 'react-router'
import { GROUP_LABELS, TOOL_DETAILS, TOOL_GROUPS, toolPath, type EnabledTool, type ToolGroup } from './tools'
import { useI18n } from './i18n'
import { activeTask, type Task } from './tasks'
import Icon from './components/Icon'
import ToolIcon from './components/ToolIcon'
import RemuxStrip from './components/RemuxStrip'
import DocumentStrip from './components/DocumentStrip'
import { Meter, StatusIcon } from './components/ProgressPanel'
import EmptyState from './components/EmptyState'

const shortcuts = ['remux', 'doc-to-markdown', 'file-gatherer', 'cache-purge']

function TaskList({ tasks, empty }: { tasks: Task[]; empty: string }) {
  const { t } = useI18n()
  if (!tasks.length) {
    return <EmptyState icon="activity" title={empty}><Link to="/library">{t('前往工具库，开始新任务', 'Start a task from the tool library')}</Link></EmptyState>
  }
  return (
    <section className="task-list" aria-label={t('任务列表', 'Task list')}>
      {tasks.map(({ slug, title, subject, status, job, progress }) => {
        const name = t(...TOOL_DETAILS[slug].title)
        const action = status === 'running' ? t('查看进度', 'View progress')
          : status === 'waiting' ? t('继续操作', 'Continue') : t('查看结果', 'View results')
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
  const { t } = useI18n()
  const [filter, setFilter] = useState(0)
  const sets = [tasks, tasks.filter(t => t.status === 'running'), tasks.filter(t => t.status === 'waiting'), tasks.filter(t => !activeTask(t))]
  return (
    <>
      <header className="page-head"><h1>{t('任务中心', 'Task Center')}</h1></header>
      <div className="row space-between">
        <div className="filter-group" role="group" aria-label={t('按状态筛选', 'Filter by status')}>
          {[t('全部', 'All'), t('进行中', 'Running'), t('等你操作', 'Needs input'), t('已结束', 'Finished')].map((name, i) =>
            <button key={i} aria-pressed={filter === i} onClick={() => setFilter(i)}>{name} {sets[i].length}</button>
          )}
        </div>
        <Link className="btn sm" to="/library"><Icon name="plus" size={15} />{t('新建任务', 'New task')}</Link>
      </div>
      <TaskList tasks={sets[filter]} empty={t('当前没有这类任务', 'No tasks in this view')} />
      <p className="hint">{t('这里显示每个工具的最近一次任务。切换工具时任务会继续，请保持 Toolkit 窗口和服务开启。', 'Each tool shows its latest task. Tasks continue when you switch tools. Keep this window and the Toolkit service open.')}</p>
    </>
  )
}

export function Library({ tools }: { tools: EnabledTool[] }) {
  const { t } = useI18n()
  const [group, setGroup] = useState<ToolGroup | 'all'>('all')
  const options = ['all', ...TOOL_GROUPS.filter(g => tools.some(tool => tool.group === g))] as const
  return (
    <>
      <header className="page-head"><h1>{t('工具库', 'Tool Library')}</h1></header>
      <div className="filter-group" role="group" aria-label={t('工具分类', 'Tool categories')}>
        {options.map(g => (
          <button key={g} aria-pressed={g === group} onClick={() => setGroup(g)}>
            {g === 'all' ? t('全部 ', 'All ') + tools.length : t(GROUP_LABELS[g][0], GROUP_LABELS[g][1])}
          </button>
        ))}
      </div>
      <div className="library-grid">
        {tools.filter(tool => group === 'all' || tool.group === group).map(tool => (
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
  const { t } = useI18n()
  const ordered = [...tools].sort((a, b) =>
    (shortcuts.indexOf(a.slug) < 0 ? 4 : shortcuts.indexOf(a.slug)) -
    (shortcuts.indexOf(b.slug) < 0 ? 4 : shortcuts.indexOf(b.slug)))
  const recent = [...tasks].sort((a, b) => Number(activeTask(b)) - Number(activeTask(a))).slice(0, 4)
  return (
    <>
      <header className="page-head"><h1>{t('工作台', 'Workspace')}</h1></header>
      <section className="shortcuts" aria-label={t('常用工具', 'Quick access')}>
        {ordered.slice(0, 4).map(tool => (
          <Link key={tool.slug} to={toolPath(tool.slug)}>
            <ToolIcon slug={tool.slug} />{tool.title}
          </Link>
        ))}
      </section>
      <div className="row space-between recent-head">
        <h2>{t('最近任务', 'Recent tasks')}</h2>
        <Link to="/jobs" className="quiet-link">{t('查看全部', 'View all')} <Icon name="chevron" size={14} /></Link>
      </div>
      <TaskList tasks={recent} empty={t('还没有任务', 'No tasks yet')} />
    </>
  )
}
