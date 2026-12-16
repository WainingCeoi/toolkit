import { useContext, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import { LanguageContext, useI18n, type LanguageMode } from '../i18n'
import { MODES, useTheme } from '../theme'
import Icon, { type IconName } from './Icon'

interface MenuProps<T extends string> {
  icon: IconName
  label: string
  value: T
  options: readonly { value: T; label: string; short?: string }[]
  onSelect: (value: T) => void
}

function PreferenceMenu<T extends string>({ icon, label, value, options, onSelect }: MenuProps<T>) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const id = useId()
  const current = options.find(option => option.value === value)!

  useLayoutEffect(() => {
    if (!open) return
    menu.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus()
    function outside(event: Event) {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
    }
  }, [open])

  function close() {
    setOpen(false)
    button.current?.focus()
  }

  function keyboard(event: KeyboardEvent) {
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      event.stopPropagation()
      close()
      return
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    if (!menu.current) {
      setOpen(true)
      return
    }
    const items = Array.from(menu.current.querySelectorAll('button'))
    const index = items.findIndex(item => item === document.activeElement)
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
      : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
    items[next]?.focus()
  }

  return (
    <div ref={root} className="preference" onKeyDown={keyboard}>
      <button type="button" ref={button} className="preference-trigger"
        aria-haspopup="menu" aria-expanded={open} aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}>
        <Icon name={icon} size={16} />
        <span>{label}</span>
        <span className="preference-value">{current.short ?? current.label}</span>
        <Icon name="chevron" size={13} />
      </button>
      {open && (
        <div ref={menu} id={id} role="menu" aria-label={label} className="preference-menu">
          {options.map(option => (
            <button key={option.value} type="button" tabIndex={-1} role="menuitemradio"
              aria-checked={value === option.value}
              onClick={() => { onSelect(option.value); close() }}>
              {value === option.value && <Icon name="check" size={15} />}
              <span>{option.label}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export default function Preferences() {
  const { mode, setMode } = useContext(LanguageContext)
  const { t } = useI18n()
  const [theme, setTheme] = useTheme()
  const labels = { auto: t('跟随系统', 'System'), light: t('浅色', 'Light'), dark: t('深色', 'Dark') }
  return (
    <>
      <PreferenceMenu<LanguageMode> label={t('语言', 'Language')} icon="globe" value={mode} onSelect={setMode}
        options={[
          { value: 'auto', label: '自动 / Auto', short: t('自动', 'Auto') },
          { value: 'zh', label: '简体中文' },
          { value: 'en', label: 'English' },
        ]} />
      <PreferenceMenu label={t('外观', 'Appearance')} icon="appearance" value={theme} onSelect={setTheme}
        options={MODES.map(value => ({ value, label: labels[value] }))} />
    </>
  )
}
