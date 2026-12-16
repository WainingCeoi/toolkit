import { createContext, useContext } from 'react'
import { chineseError } from './errors'

export type Language = 'zh' | 'en'
export type LanguageMode = 'auto' | Language
export type Translate = (zh: string, en: string) => string

interface LanguageSettings {
  language: Language
  mode: LanguageMode
  setMode: (mode: LanguageMode) => void
}

export const LanguageContext = createContext<LanguageSettings>({
  language: 'zh', mode: 'auto', setMode: () => {},
})

// Stable functions let progress messages change language without restarting requests.
const translations = {
  zh: { t: (zh: string) => zh, errorText: chineseError },
  en: { t: (_zh: string, en: string) => en, errorText: (message: string) => message },
}

export function useI18n(): { language: Language; t: Translate; errorText: (message: string) => string } {
  const { language } = useContext(LanguageContext)
  return { language, ...translations[language] }
}

export function counted(n: number, singular: string, plural = singular + 's') {
  return n + ' ' + (n === 1 ? singular : plural)
}
