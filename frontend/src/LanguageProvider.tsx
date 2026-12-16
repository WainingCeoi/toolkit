import { useCallback, useEffect, useLayoutEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import { LanguageContext, type Language, type LanguageMode } from './i18n'

const KEY = 'toolkit-language'

function storedMode(): LanguageMode {
  try {
    const value = localStorage.getItem(KEY)
    if (value === 'zh' || value === 'en') return value
  } catch { /* Storage is optional. */ }
  return 'auto'
}

function browserLanguage(): Language {
  const locale = navigator.language || navigator.languages?.[0] || Intl.DateTimeFormat().resolvedOptions().locale
  return /^zh(?:[-_]|$)/i.test(locale) ? 'zh' : 'en'
}

function subscribe(notify: () => void) {
  window.addEventListener('languagechange', notify)
  return () => window.removeEventListener('languagechange', notify)
}

export default function LanguageProvider({ children }: { children: ReactNode }) {
  const [mode, changeMode] = useState(storedMode)
  const automatic = useSyncExternalStore(subscribe, browserLanguage)
  const language = mode === 'auto' ? automatic : mode
  const setMode = useCallback((value: LanguageMode) => {
    changeMode(value)
    try {
      localStorage.setItem(KEY, value)
    } catch { /* Keep the choice in memory when storage is blocked. */ }
  }, [])

  useLayoutEffect(() => {
    document.documentElement.lang = language === 'zh' ? 'zh-CN' : 'en'
  }, [language])

  useEffect(() => {
    function onStorage(event: StorageEvent) {
      if (event.key === KEY || event.key === null) changeMode(storedMode())
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  const value = useMemo(() => ({ language, mode, setMode }), [language, mode, setMode])
  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>
}
