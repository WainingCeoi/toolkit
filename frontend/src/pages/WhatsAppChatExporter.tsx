import { useEffect, useState } from 'react'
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

function chatDetails(chat: WhatsAppChat, nameCounts: Map<string, number>) {
  const type = chat.type === 'group' ? '群聊' : '单聊'
  return (nameCounts.get(chat.name) ?? 0) > 1 ? `${type} · ID ${chat.id}` : type
}

function chatProgress(chatLoad: ChatLoad, download: Download, chatName?: string): ProgressPanelProps {
  if (chatLoad.status === 'loading') return { status: 'running', title: '正在读取本机会话', step: 0 }
  if (chatLoad.status === 'error') return { status: 'failed', title: '无法读取会话', detail: chatLoad.message }
  if (!chatLoad.chats.length) {
    return { status: 'waiting', title: '尚未找到会话', detail: '请在运行 Toolkit 的 Mac 上打开 WhatsApp，完成同步后重新载入。' }
  }
  if (download.status === 'working') {
    return { status: 'running', title: `正在导出「${chatName}」`, detail: '正在打包并下载消息、附件和贴纸，请保持窗口开启。', step: 2 }
  }
  if (download.status === 'error') return { status: 'failed', title: '导出未完成', detail: download.message }
  if (download.status === 'saved') {
    return { status: 'done', title: '已发起 ZIP 下载', detail: '请在浏览器下载列表中查看保存进度。' }
  }
  return {
    status: 'waiting',
    title: '选择要导出的会话',
    detail: '每次导出一个会话。ZIP 包含消息、回复和回应记录，以及本机可用的附件和贴纸。',
    step: 1,
  }
}

export default function WhatsAppChatExporter() {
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
  const subject = selectedChat && `${selectedChat.name} · ${chatDetails(selectedChat, nameCounts)}`
  const progress = chatProgress(chatLoad, download, selectedChat?.name)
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
      <ProgressPanel {...progress} steps={['读取会话', '选择会话', '导出 ZIP']} />
      {download.status === 'idle' && chats.length > 0 && (
        <>
          <div className="row">
            <input
              className="control grow"
              type="search"
              aria-label="搜索会话"
              placeholder="搜索会话名称或 ID"
              value={search}
              onChange={event => setSearch(event.target.value)}
            />
            <select
              aria-label="会话类型"
              className="control chat-filter"
              value={filter}
              onChange={event => setFilter(event.target.value as ChatFilter)}
            >
              <option value="all">全部会话</option>
              <option value="group">群聊</option>
              <option value="direct">单聊</option>
            </select>
          </div>
          {matches.length ? (
            <div className="doc-chats" role="radiogroup" aria-label="选择会话">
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
                  <small>{chatDetails(chat, nameCounts)}</small>
                </label>
              ))}
            </div>
          ) : (
            <p role="status" className="hint">没有匹配的会话。</p>
          )}
        </>
      )}
      {download.status !== 'idle' && (
        <>
          <h2>导出内容</h2>
          <div className="doc-line">
            <ToolIcon slug="whatsapp" size={32} />
            <span className="grow">{download.status === 'saved' ? download.filename : subject}</span>
            <small>ZIP</small>
          </div>
          <p className="hint">messages.jsonl 和本机可用的附件、贴纸</p>
        </>
      )}
      {download.status === 'idle' && subject && <strong aria-live="polite">{subject}</strong>}
      <div className="row">
        {download.status === 'idle' && (
          <>
            <Button variant="primary" onClick={exportChat} disabled={!selectedChat}>
              <Icon name="download" size={16} /> 导出 ZIP
            </Button>
            {chatLoad.status !== 'loading' && (
              <Button onClick={() => { reset(); setChatLoad({ status: 'loading' }) }}>重新载入</Button>
            )}
          </>
        )}
        {download.status === 'error' && <Button variant="primary" onClick={exportChat}>重试导出</Button>}
        {(download.status === 'saved' || download.status === 'error') && (
          <Button onClick={reset}>重新选择会话</Button>
        )}
      </div>
    </div>
  )
}
