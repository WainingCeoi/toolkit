import React, { type ReactNode } from 'react'
import { useI18n } from '../i18n'

function ErrorNotice({ message }: { message: string }) {
  const { t, errorText } = useI18n()
  return (
    <div className="note error" style={{ margin: 24 }} role="alert">
      <strong>{t('工具遇到错误', 'Something went wrong')}</strong>
      <div style={{ marginTop: 6, font: '12px var(--mono)' }}>{errorText(message)}</div>
      <button type="button" className="btn" style={{ marginTop: 12 }} onClick={() => window.location.reload()}>
        {t('重新加载', 'Reload')}
      </button>
    </div>
  )
}

interface ErrorBoundaryProps {
  children: ReactNode
}

// unknown, not Error: a page can throw a non-Error value.
interface ErrorBoundaryState {
  error: unknown
}

export default class ErrorBoundary extends React.Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  constructor(props: ErrorBoundaryProps) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    return { error }
  }

  render() {
    if (this.state.error) {
      const { error } = this.state
      const message = error instanceof Error ? error.message : String(error)
      return <ErrorNotice message={message} />
    }
    return this.props.children
  }
}
