import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import WhatsAppChatExporter from './WhatsAppChatExporter'

const chats = [
  { id: 41, name: 'Alex', type: 'direct' },
  { id: 42, name: 'Alex', type: 'direct' },
  { id: 99, name: '周末群聊', type: 'group' },
]

function exportButton() {
  return screen.getByRole('button', { name: '导出 ZIP' }) as HTMLButtonElement
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('replaces the selected chat even when filters hide it', async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(Response.json({ chats }))
  vi.stubGlobal('fetch', fetchMock)
  render(<WhatsAppChatExporter />)

  expect(exportButton().disabled).toBe(true)
  const first = await screen.findByRole<HTMLInputElement>('radio', { name: /Alex.*单聊.*ID 41/ })
  const second = screen.getByRole<HTMLInputElement>('radio', { name: /Alex.*单聊.*ID 42/ })
  fireEvent.click(first)
  fireEvent.click(second)
  expect(first.checked).toBe(false)
  expect(second.checked).toBe(true)

  fireEvent.change(screen.getByLabelText('会话类型'), { target: { value: 'group' } })
  fireEvent.change(screen.getByLabelText('搜索会话'), { target: { value: '周末' } })
  expect(screen.queryByRole('radio', { name: /Alex.*ID 42/ })).toBeNull()
  expect(screen.getByText('Alex · 单聊 · ID 42')).toBeTruthy()
  expect(exportButton().disabled).toBe(false)
  const group = screen.getByRole('radio', { name: /周末群聊.*群聊/ })
  fireEvent.click(group)

  fireEvent.change(screen.getByLabelText('搜索会话'), { target: { value: '' } })
  fireEvent.change(screen.getByLabelText('会话类型'), { target: { value: 'all' } })
  expect(screen.getAllByRole('radio', { checked: true })).toEqual([group])
  expect(fetchMock).toHaveBeenCalledTimes(1)
})
