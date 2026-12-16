import { memo, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Link, useLocation, useNavigate } from 'react-router'
import { api, retryingLoad } from './api'
import { useJobs } from './jobs'
import ErrorBoundary from './components/ErrorBoundary'
import Preferences from './components/Preferences'
import { useI18n } from './i18n'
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
  ['/', ['工作台', 'Workspace'], 'grid'],
  ['/jobs', ['任务中心', 'Task Center'], 'activity'],
  ['/library', ['工具库', 'Tool Library'], 'package'],
] as const

function ToolSearch({ tools }: { tools: EnabledTool[] }) {
  const { t } = useI18n()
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
        aria-label={t('搜索工具', 'Search tools')} placeholder={t('搜索工具', 'Search tools')}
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
          {!matches.length && <span>{t('没有匹配的工具', 'No matching tools')}</span>}
        </div>
      )}
    </div>
  )
}

function ServiceStatus() {
  const { t } = useI18n()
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
      <summary><Icon name="monitor" size={16} />{health ? t('本地服务', 'Local services') : t('正在连接服务', 'Connecting…')}<Icon name="chevron" size={13} /></summary>
      {health && (['ffmpeg', 'soffice'] as const).map(key => (
        <div key={key}>
          {key === 'ffmpeg' ? 'FFmpeg' : 'LibreOffice'}
          <span className={health[key] ? 'status-done' : 'status-waiting'}>{health[key] ? t('可用', 'Available') : t('未安装', 'Not installed')}</span>
        </div>
      ))}
    </details>
  )
}

const ToolHost = memo(function ToolHost({ slug, active }: { slug: ToolSlug; active: boolean }) {
  const { t } = useI18n()
  const Page = PAGES[slug]
  return (
    <div className="tool-host" hidden={!active}>
      <ToolActiveContext.Provider value={active}>
        <ToolSlugContext.Provider value={slug}>
          <ErrorBoundary>
            <Suspense fallback={<div className="loading">{t('正在载入工具…', 'Loading tool…')}</div>}>
              <Page />
            </Suspense>
          </ErrorBoundary>
        </ToolSlugContext.Provider>
      </ToolActiveContext.Provider>
    </div>
  )
})

export default function Layout() {
  const { t } = useI18n()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const [categories, setCategories] = useState<Category[]>([])
  const [toolsError, setToolsError] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const tools = useMemo(() => enabledTools(categories, t), [categories, t])
  const { jobs, dismiss } = useJobs()
  const [busy, setBusy] = useState<Record<string, number>>({})
  const [activities, setActivities] = useState<Record<string, Activity>>({})
  const tasks = useMemo(() => workspaceTasks(jobs, activities, t), [jobs, activities, t])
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
      <a className="skip-link" href="#workspace-content" onClick={e => { e.preventDefault(); main.current?.focus() }}>{t('跳到主要内容', 'Skip to main content')}</a>
      <aside className="rail">
        <Link to="/" className="brand"><Icon name="toolkit" size={24} />Toolkit</Link>
        <nav className="navigation" aria-label={t('主导航', 'Main navigation')}>
          {sections.map(([path, text, icon]) => (
            <NavLink key={path} to={path} end>
              <Icon name={icon} size={18} />{t(text[0], text[1])}
              {path === '/jobs' && count > 0 && <small>{count}</small>}
            </NavLink>
          ))}
        </nav>
        <div className="open-label">{t('已打开', 'Open tools')}</div>
        <nav className="open-tools" aria-label={t('已打开的工具', 'Open tools')} ref={sidebar}>
          {tabs.map(slug => {
            const tool = TOOL_DETAILS[slug]
            const name = t(...tool.title)
            const locked = busy[slug] > 0 || tasks.some(t => t.slug === slug && t.status === 'running')
            return (
              <div key={slug} className={'open-tool' + (activeSlug === slug ? ' current' : '')}>
                <NavLink to={toolPath(slug)} aria-label={name} title={name}>
                  <Icon name={tool.icon} size={16} />
                  <span>{tool.shortTitle ? t(...tool.shortTitle) : name}</span>
                </NavLink>
                <button type="button" disabled={locked} onClick={() => close(slug)}
                  title={locked ? t('任务进行中，暂时无法关闭', 'This tool is still running') : t('关闭工具', 'Close tool')}
                  aria-label={t('关闭', 'Close ') + name}>
                  <Icon name="close" size={13} />
                </button>
              </div>
            )
          })}
          {!tabs.length && <span className="open-empty">{t('从工具库打开工具', 'Open a tool from the library')}</span>}
        </nav>
        <ServiceStatus />
        <Preferences />
      </aside>
      <main id="workspace-content" tabIndex={-1} ref={main} onScroll={e => scrolls.current.set(pathname, e.currentTarget.scrollTop)}>
        <div className="workspace">
          <ToolSearch tools={tools} />
          {toolsError && <p className="service-error" role="alert">{t('服务连接失败，正在重试…', 'Service unavailable. Retrying…')}</p>}
          {pathname === '/' && <Home tools={tools} tasks={tasks} />}
          {pathname === '/library' && <Library tools={tools} />}
          {pathname === '/jobs' && <TaskCenter tasks={tasks} />}
          {!activeSlug && !sections.some(([path]) => path === pathname) && (
            <p className="loading">{t('找不到页面，', 'Page not found. ')}<Link to="/">{t('返回工作台', 'Back to workspace')}</Link></p>
          )}
          {!loaded && !toolsError && !activeSlug && pathname !== '/jobs' && <p role="status">{t('正在载入工具…', 'Loading tools…')}</p>}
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
