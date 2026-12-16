import { useEffect, useState } from 'react'
import { useI18n, type Translate } from '../i18n'
import { api, saveBlob } from '../api'
import Button from '../components/Button'
import Icon from '../components/Icon'
import ProgressPanel, { type ProgressPanelProps } from '../components/ProgressPanel'
import ToolHeader from '../components/ToolHeader'
import ToolIcon from '../components/ToolIcon'
import { useToolActive, useToolActivity, useToolBusy } from '../toolHost'
import type { WhatsAppChat } from '../types/api'
import './documents.css'

type ChatFilter = 'all' | WhatsAppChat['type']

type ChatLoad =
  | { status: 'loading' }
  | { status: 'ready'; chats: WhatsAppChat[] }
  | { status: 'error'; message: string }

type Download =
  | { status: 'idle' | 'working' }
  | { status: 'saved'; filename: string }
  | { status: 'error'; message: string }

function chatDetails(chat: WhatsAppChat, nameCounts: Map<string, number>, t: Translate) {
  const type = chat.type === 'group' ? t('群聊', 'Group chat') : t('单聊', 'Direct chat')
  return (nameCounts.get(chat.name) ?? 0) > 1 ? `${type} · ID ${chat.id}` : type
}

function chatProgress(
  chatLoad: ChatLoad,
  download: Download,
  chatName: string | undefined,
  errorText: (message: string) => string,
  t: Translate,
): ProgressPanelProps {
  if (chatLoad.status === 'loading') return { status: 'running', title: t('正在读取本机会话', 'Loading local chats'), step: 0 }
  if (chatLoad.status === 'error') return { status: 'failed', title: t('无法读取会话', 'Could not load chats'), detail: errorText(chatLoad.message) }
  if (!chatLoad.chats.length) {
    return {
      status: 'waiting', title: t('尚未找到会话', 'No chats found'),
      detail: t('请在运行 Toolkit 的 Mac 上打开 WhatsApp，完成同步后重新载入。',
        'Open WhatsApp on the Mac running Toolkit. Reload the list once your chats have synced.'),
    }
  }
  if (download.status === 'working') {
    return {
      status: 'running', title: t(`正在导出「${chatName}」`, `Exporting “${chatName}”`), step: 2,
      detail: t('正在打包并下载消息、附件和贴纸，请保持窗口开启。',
        'Keep this window open while Toolkit packages and downloads messages, attachments, and stickers.'),
    }
  }
  if (download.status === 'error') return { status: 'failed', title: t('导出未完成', 'Export failed'), detail: errorText(download.message) }
  if (download.status === 'saved') {
    return {
      status: 'done', title: t('已发起 ZIP 下载', 'ZIP download started'),
      detail: t('请在浏览器下载列表中查看保存进度。', 'Check progress in your browser’s downloads list.'),
    }
  }
  return {
    status: 'waiting',
    title: t('选择要导出的会话', 'Choose a chat to export'),
    detail: t('每次导出一个会话。ZIP 包含消息、回复和回应记录，以及本机可用的附件和贴纸。',
      'Export one chat at a time. The ZIP includes messages, replies, reactions, and locally available attachments and stickers.'),
    step: 1,
  }
}

export default function WhatsAppChatExporter() {
  const { t, errorText } = useI18n()
  const [chatLoad, setChatLoad] = useState<ChatLoad>({ status: 'loading' })
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<ChatFilter>('all')
  const [selectedChatId, setSelectedChatId] = useState<number | null>(null)
  const [download, setDownload] = useState<Download>({ status: 'idle' })
  const active = useToolActive()
  const exporting = download.status === 'working'
  useToolBusy(exporting)

  useEffect(() => {
    if (!active || chatLoad.status !== 'loading') return
    let cancelled = false
    api.whatsappChats().then(
      ({ chats }) => {
        if (!cancelled) setChatLoad({ status: 'ready', chats })
      },
      (error: Error) => {
        if (!cancelled) setChatLoad({ status: 'error', message: error.message })
      },
    )
    return () => { cancelled = true }
  }, [active, chatLoad.status])

  const chats = chatLoad.status === 'ready' ? chatLoad.chats : []
  const selectedChat = chats.find(chat => chat.id === selectedChatId)
  const nameCounts = new Map<string, number>()
  for (const { name } of chats) nameCounts.set(name, (nameCounts.get(name) ?? 0) + 1)
  const subject = selectedChat && `${selectedChat.name} · ${chatDetails(selectedChat, nameCounts, t)}`
  const progress = chatProgress(chatLoad, download, selectedChat?.name, errorText, t)
  useToolActivity(!active && chatLoad.status === 'loading' ? null : progress.status, progress.title, subject)

  const query = search.trim().toLowerCase()
  const matches = chats.filter(chat =>
    (filter === 'all' || chat.type === filter)
    && (chat.name.toLowerCase().includes(query) || String(chat.id).includes(query)),
  )

  function reset() {
    setSelectedChatId(null)
    setDownload({ status: 'idle' })
    setSearch('')
    setFilter('all')
  }

  async function exportChat() {
    if (!selectedChat || exporting) return
    setDownload({ status: 'working' })
    try {
      const { blob, filename } = await api.whatsappExport(selectedChat.id)
      saveBlob(blob, filename)
      setDownload({ status: 'saved', filename })
    } catch (error) {
      setDownload({ status: 'error', message: (error as Error).message })
    }
  }

  return (
    <div className="documents">
      <ToolHeader slug="whatsapp" />
      <ProgressPanel {...progress} steps={[t('读取会话', 'Load chats'), t('选择会话', 'Choose chat'), t('导出 ZIP', 'Export ZIP')]} />
      {download.status === 'idle' && chats.length > 0 && (
        <>
          <div className="row">
            <input
              className="control grow"
              type="search"
              aria-label={t('搜索会话', 'Search chats')}
              placeholder={t('搜索会话名称或 ID', 'Search by chat name or ID')}
              value={search}
              onChange={event => setSearch(event.target.value)}
            />
            <select
              aria-label={t('会话类型', 'Chat type')}
              className="control chat-filter"
              value={filter}
              onChange={event => setFilter(event.target.value as ChatFilter)}
            >
              <option value="all">{t('全部会话', 'All chats')}</option>
              <option value="group">{t('群聊', 'Group chats')}</option>
              <option value="direct">{t('单聊', 'Direct chats')}</option>
            </select>
          </div>
          {matches.length ? (
            <div className="doc-chats" role="radiogroup" aria-label={t('选择会话', 'Choose chat')}>
              {matches.map(chat => (
                <label className="doc-line" key={chat.id}>
                  <input
                    type="radio"
                    name="whatsapp-chat"
                    checked={selectedChatId === chat.id}
                    onChange={() => setSelectedChatId(chat.id)}
                  />
                  <ToolIcon slug="whatsapp" size={32} />
                  <span className="grow">{chat.name}</span>
                  <small>{chatDetails(chat, nameCounts, t)}</small>
                </label>
              ))}
            </div>
          ) : (
            <p role="status" className="hint">{t('没有匹配的会话。', 'No matching chats.')}</p>
          )}
        </>
      )}
      {download.status !== 'idle' && (
        <>
          <h2>{t('导出内容', 'Export contents')}</h2>
          <div className="doc-line">
            <ToolIcon slug="whatsapp" size={32} />
            <span className="grow">{download.status === 'saved' ? download.filename : subject}</span>
            <small>ZIP</small>
          </div>
          <p className="hint">{t('messages.jsonl 和本机可用的附件、贴纸', 'messages.jsonl and locally available attachments and stickers')}</p>
        </>
      )}
      {download.status === 'idle' && subject && <strong aria-live="polite">{subject}</strong>}
      <div className="row">
        {download.status === 'idle' && (
          <>
            <Button variant="primary" onClick={exportChat} disabled={!selectedChat}>
              <Icon name="download" size={16} /> {t('导出 ZIP', 'Export ZIP')}
            </Button>
            {chatLoad.status !== 'loading' && (
              <Button onClick={() => { reset(); setChatLoad({ status: 'loading' }) }}>{t('重新载入', 'Reload chats')}</Button>
            )}
          </>
        )}
        {download.status === 'error' && <Button variant="primary" onClick={exportChat}>{t('重试导出', 'Retry export')}</Button>}
        {(download.status === 'saved' || download.status === 'error') && (
          <Button onClick={reset}>{t('重新选择会话', 'Choose another chat')}</Button>
        )}
      </div>
    </div>
  )
}
