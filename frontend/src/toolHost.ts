// A hidden tool stays mounted but must stop working; pages gate their timers on useToolActive.

import { createContext, useContext, useEffect } from 'react'
import type { ProgressStatus } from './components/ProgressPanel'

export const ToolActiveContext = createContext(true)

/** True while this tool's tab is visible; true outside a host. */
export function useToolActive(): boolean {
  return useContext(ToolActiveContext)
}

export const ToolSlugContext = createContext('')

export const ToolBusyContext = createContext<(slug: string, busy: boolean) => void>(
  () => {},
)

/** Holds this tool's tab open while page-local async work is in flight. */
export function useToolBusy(busy: boolean): void {
  const slug = useContext(ToolSlugContext)
  const setBusy = useContext(ToolBusyContext)
  useEffect(() => {
    if (!slug || !busy) return
    setBusy(slug, true)
    return () => setBusy(slug, false)
  }, [slug, busy, setBusy])
}

export interface ToolActivity {
  status: ProgressStatus
  title: string
  subject?: string
}

export const ToolActivityContext = createContext<(slug: string, activity: ToolActivity | null) => void>(() => {})
export const ToolBackContext = createContext<() => void>(() => {})

/** Page-owned requests and confirmation steps have no server-side job ID. */
export function useToolActivity(status: ProgressStatus | null, title: string, subject?: string) {
  const slug = useContext(ToolSlugContext)
  const publish = useContext(ToolActivityContext)
  useEffect(() => {
    if (slug) publish(slug, status ? { status, title, subject } : null)
  }, [slug, status, title, subject, publish])
  useEffect(() => () => { if (slug) publish(slug, null) }, [slug, publish])
}
