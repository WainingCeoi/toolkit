import { useRef, useState, type ReactNode } from 'react'
import Icon from './Icon'
import { formatBytes } from '../formatBytes'
import { useI18n } from '../i18n'

interface FileDropProps {
  accept?: string
  files: File[]
  onChange: (files: File[]) => void
  hint?: string
  renderFile?: (file: File, size: string) => ReactNode
}

export default function FileDrop({ accept, files, onChange, hint, renderFile }: FileDropProps) {
  const { t } = useI18n()
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)

  function addFiles(list: FileList | null) {
    if (!list) return
    onChange([...files, ...Array.from(list)])
  }

  return (
    <div className="field">
      <div
        className={`filedrop ${drag ? 'drag' : ''}`}
        onClick={() => input.current?.click()}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.current?.click() }
        }}
        role="button"
        aria-label={hint || t('选择要上传的文件', 'Choose files to upload')}
        tabIndex={0}
        onDragOver={(e) => {
          e.preventDefault()
          setDrag(true)
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDrag(false)
          addFiles(e.dataTransfer.files)
        }}
      >
        <span className="upload-icon"><Icon name="upload" size={23} /></span>
        <span>{hint || t('拖放文件到此处，或点击选择', 'Drop files here or click to browse')}</span>
        {accept && <span className="filedrop-caption">{accept.split(',').join(' · ')}</span>}
        <input
          ref={input}
          type="file"
          multiple
          accept={accept}
          onChange={(e) => {
            addFiles(e.target.files)
            e.target.value = ''
          }}
        />
      </div>
      {files.length > 0 && (
        <ul className="filelist">
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`}>
              {renderFile ? renderFile(f, formatBytes(f.size)) : <span>{f.name} · {formatBytes(f.size)}</span>}
              <button type="button" aria-label={t('移除 ', 'Remove ') + f.name} onClick={() => onChange(files.filter((_, j) => j !== i))}>
                <Icon name="close" size={14} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
