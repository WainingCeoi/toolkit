import { memo, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Link, useLocation, useNavigate } from 'react-router'
import { api, retryingLoad } from './api'
import { useJobs } from './jobs'
import ErrorBoundary from './components/ErrorBoundary'
import ThemeToggle from './components/ThemeToggle'
import Home, { TaskCenter, Library } from './Home'
import { PAGES, isToolSlug, type ToolSlug } from './pages'
import { enabledTools, TOOL_DETAILS, toolPath, type EnabledTool } from './tools'
import Icon from './components/Icon'
import { readSession, writeSession } from './sessionStore'
import { nextTabAfterClose, parseToolSlug, restoreTabs, tabOrder } from './tabs'
import {
  ToolActiveContext, ToolBusyContext, ToolSlugContext, ToolActivityContext,
  ToolBackContext, type ToolActivity,
} from './toolHost'
import { activeTask, workspaceTasks, type Activity } from './tasks'
import type { Category, Health } from './types/api'

const TABS_KEY = 'toolkit.openTabs'
const sections = [
  ['/', '工作台', 'grid'],
  ['/jobs', '任务中心', 'activity'],
  ['/library', '工具库', 'package'],
] as const

function ToolSearch({ tools }: { tools: EnabledTool[] }) {
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const ref = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  const value = query.trim().toLowerCase()
  const matches = tools.filter(tool => tool.search.includes(value))
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const target = e.target as HTMLElement
      if (e.key === '/' && !e.metaKey && !e.ctrlKey && !target.isContentEditable && !target.closest('input,textarea,select')) {
        e.preventDefault()
        ref.current?.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <div className="tool-search" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setQuery('') }}>
      <Icon name="search" size={17} />
      <input
        ref={ref} value={query} type="search" autoComplete="off" spellCheck={false}
        aria-label="搜索工具" placeholder="搜索工具"
        onChange={e => { setQuery(e.target.value); setIndex(0) }}
        onKeyDown={e => {
          if (e.key === 'Escape') {
            setQuery('')
            ref.current?.blur()
          }
          if (!value || !matches.length) return
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault()
            setIndex((index + (e.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length)
          }
          if (e.key === 'Enter' && matches[index] && !e.nativeEvent.isComposing) {
            void navigate(toolPath(matches[index].slug))
            setQuery('')
            ref.current?.blur()
          }
        }}
      />
      <kbd>/</kbd>
      {value && (
        <div className="search-results">
          {matches.map((tool, i) => (
            <Link key={tool.slug} to={toolPath(tool.slug)} className={i === index ? 'highlight' : ''} onClick={() => setQuery('')}>
              <Icon name={tool.icon} size={16} />{tool.title}
            </Link>
          ))}
          {!matches.length && <span>没有匹配的工具</span>}
        </div>
      )}
    </div>
  )
}

function ServiceStatus() {
  const [health, setHealth] = useState<Health | null>(null)
  useEffect(() => {
    const loader = retryingLoad(api.health, setHealth, () => setHealth(null))
    window.addEventListener('focus', loader.reload)
    return () => {
      loader.stop()
      window.removeEventListener('focus', loader.reload)
    }
  }, [])
  return (
    <details className="service-status">
      <summary><Icon name="monitor" size={15} />{health ? '本地服务' : '正在连接服务'}<Icon name="chevron" size={13} /></summary>
      {health && (['ffmpeg', 'soffice'] as const).map(key => (
        <div key={key}>
          {key === 'ffmpeg' ? 'FFmpeg' : 'LibreOffice'}
          <span className={health[key] ? 'status-done' : 'status-waiting'}>{health[key] ? '可用' : '未安装'}</span>
        </div>
      ))}
    </details>
  )
}

const ToolHost = memo(function ToolHost({ slug, active }: { slug: ToolSlug; active: boolean }) {
  const Page = PAGES[slug]
  return (
    <div className="tool-host" hidden={!active}>
      <ToolActiveContext.Provider value={active}>
        <ToolSlugContext.Provider value={slug}>
          <ErrorBoundary>
            <Suspense fallback={<div className="loading">正在载入工具…</div>}>
              <Page />
            </Suspense>
          </ErrorBoundary>
        </ToolSlugContext.Provider>
      </ToolActiveContext.Provider>
    </div>
  )
})

export default function Layout() {
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const [categories, setCategories] = useState<Category[]>([])
  const [toolsError, setToolsError] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const tools = useMemo(() => enabledTools(categories), [categories])
  const { jobs, dismiss } = useJobs()
  const [busy, setBusy] = useState<Record<string, number>>({})
  const [activities, setActivities] = useState<Record<string, Activity>>({})
  const tasks = useMemo(() => workspaceTasks(jobs, activities), [jobs, activities])
  const count = tasks.filter(activeTask).length

  // A page can have a local request and a tracked job in flight at once.
  const setToolBusy = useCallback((slug: string, active: boolean) => {
    setBusy(prev => ({ ...prev, [slug]: (prev[slug] ?? 0) + (active ? 1 : -1) }))
  }, [])
  const publish = useCallback((slug: string, activity: ToolActivity | null) => {
    const now = Date.now()
    setActivities(prev => {
      if (!prev[slug] && !activity) return prev
      const next = { ...prev }
      if (activity) next[slug] = { ...activity, time: prev[slug]?.time ?? now }
      else delete next[slug]
      return next
    })
  }, [])

  const raw = parseToolSlug(pathname)
  const activeSlug = raw && isToolSlug(raw) ? raw : null
  const [open, setOpen] = useState(() => restoreTabs(readSession(TABS_KEY), isToolSlug))
  const [previous, setPrevious] = useState('')
  const [back, setBack] = useState('/')
  if (previous !== pathname) {
    setPrevious(pathname)
    if (activeSlug && !open.includes(activeSlug)) setOpen([...open, activeSlug])
    if (sections.some(([path]) => path === pathname)) setBack(pathname)
  }

  // The current session keeps its spatial order. Only reload consumes recency.
  useEffect(() => {
    const recent = restoreTabs(readSession(TABS_KEY), isToolSlug).filter(slug => open.includes(slug))
    const order = tabOrder(activeSlug && open.includes(activeSlug) ? [activeSlug] : [], tabOrder(recent, open))
    writeSession(TABS_KEY, JSON.stringify(order))
  }, [activeSlug, open])
  const tabs = tabOrder(open, tasks.map(t => t.slug))
  const close = (slug: ToolSlug) => {
    for (const [id, job] of Object.entries(jobs)) {
      if (job.toolPath === toolPath(slug) && job.snapshot.state !== 'running') dismiss(id)
    }
    if (slug === activeSlug) {
      const next = nextTabAfterClose(tabs, slug)
      void navigate(next ? toolPath(next) : '/', { replace: true })
    }
    setOpen(prev => prev.filter(s => s !== slug))
  }
  const goBack = useCallback(() => { void navigate(back) }, [back, navigate])

  const main = useRef<HTMLElement>(null)
  const sidebar = useRef<HTMLElement>(null)
  const scrolls = useRef(new Map<string, number>())
  useLayoutEffect(() => {
    if (main.current) main.current.scrollTop = scrolls.current.get(pathname) ?? 0
    sidebar.current?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: 'nearest' })
  }, [pathname])

  useEffect(() => {
    const loader = retryingLoad(api.tools, (cats: Category[]) => {
      setCategories(cats)
      setLoaded(true)
      setToolsError(false)
    }, () => setToolsError(true))
    window.addEventListener('focus', loader.reload)
    return () => {
      loader.stop()
      window.removeEventListener('focus', loader.reload)
    }
  }, [])

  return (
    <div className="frame">
      <a className="skip-link" href="#workspace-content" onClick={e => { e.preventDefault(); main.current?.focus() }}>跳到主要内容</a>
      <aside className="rail">
        <Link to="/" className="brand"><Icon name="toolkit" size={24} />Toolkit</Link>
        <nav className="navigation" aria-label="主导航">
          {sections.map(([path, text, icon]) => (
            <NavLink key={path} to={path} end>
              <Icon name={icon} size={18} />{text}
              {path === '/jobs' && count > 0 && <small>{count}</small>}
            </NavLink>
          ))}
        </nav>
        <div className="open-label">已打开</div>
        <nav className="open-tools" aria-label="已打开的工具" ref={sidebar}>
          {tabs.map(slug => {
            const tool = TOOL_DETAILS[slug]
            const locked = busy[slug] > 0 || tasks.some(t => t.slug === slug && t.status === 'running')
            return (
              <div key={slug} className={'open-tool' + (activeSlug === slug ? ' current' : '')}>
                <NavLink to={toolPath(slug)} aria-label={tool.title}>
                  <Icon name={tool.icon} size={16} />
                  <span>{slug === 'doc-to-markdown' ? '转 Markdown' : tool.title}</span>
                </NavLink>
                <button type="button" disabled={locked} onClick={() => close(slug)}
                  title={locked ? '任务进行中，暂时无法关闭' : '关闭工具'} aria-label={'关闭' + tool.title}>
                  <Icon name="close" size={13} />
                </button>
              </div>
            )
          })}
          {!tabs.length && <span className="open-empty">从工具库打开工具</span>}
        </nav>
        <ServiceStatus />
        <ThemeToggle />
      </aside>
      <main id="workspace-content" tabIndex={-1} ref={main} onScroll={e => scrolls.current.set(pathname, e.currentTarget.scrollTop)}>
        <div className="workspace">
          <ToolSearch tools={tools} />
          {toolsError && <p className="service-error" role="alert">服务连接失败，正在重试…</p>}
          {pathname === '/' && <Home tools={tools} tasks={tasks} />}
          {pathname === '/library' && <Library tools={tools} />}
          {pathname === '/jobs' && <TaskCenter tasks={tasks} />}
          {!activeSlug && !sections.some(([path]) => path === pathname) && (
            <p className="loading">找不到页面，<Link to="/">返回工作台</Link></p>
          )}
          {!loaded && !toolsError && !activeSlug && pathname !== '/jobs' && <p role="status">正在载入工具…</p>}
          <ToolBackContext.Provider value={goBack}>
            <ToolBusyContext.Provider value={setToolBusy}>
              <ToolActivityContext.Provider value={publish}>
                {open.map(slug => <ToolHost key={slug} slug={slug} active={activeSlug === slug} />)}
              </ToolActivityContext.Provider>
            </ToolBusyContext.Provider>
          </ToolBackContext.Provider>
        </div>
      </main>
    </div>
  )
}
