// Browse opens the native chooser on the server's machine, not the browser's.

import { useId, useState } from 'react'
import { api } from '../api'
import { useI18n } from '../i18n'
import Button from './Button'
import Icon from './Icon'

interface FolderFieldProps {
  label: string
  value: string
  onChange: (path: string) => void
  placeholder?: string
  startDir?: string
  /** Let the chooser select a bundle (*.photoslibrary) as if it were a folder. */
  packages?: boolean
}

export default function FolderField({
  label,
  value,
  onChange,
  placeholder,
  startDir,
  packages = false,
}: FolderFieldProps) {
  const { t, errorText } = useI18n()
  const id = useId()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function browse() {
    setBusy(true)
    setError(null)
    try {
      const { path } = await api.pickFolder(value || startDir, packages)
      if (path) onChange(path)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="row folder-row">
        <input
          className="control grow"
          id={id}
          value={value}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
          spellCheck={false}
        />
        <Button onClick={browse} disabled={busy} loading={busy}>
          <Icon name="folder" size={16} /> {t('浏览', 'Browse')}
        </Button>
      </div>
      {error !== null && (
        <div className="note error" style={{ marginTop: 6 }}>
          {error ? errorText(error) : t('无法打开目录选择器。', 'Could not open the folder picker.')}
        </div>
      )}
    </div>
  )
}
