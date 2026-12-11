import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import WhatsAppChatExporter from './WhatsAppChatExporter'

const chats = [
  { id: 41, name: 'Alex', type: 'direct' },
  { id: 42, name: 'Alex', type: 'direct' },
  { id: 99, name: '周末群聊', type: 'group' },
]

function exportButton() {
  return screen.getByRole('button', { name: 'Export ZIP' }) as HTMLButtonElement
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
  const first = await screen.findByRole<HTMLInputElement>('radio', { name: /Alex.*Direct chat.*ID 41/ })
  const second = screen.getByRole<HTMLInputElement>('radio', { name: /Alex.*Direct chat.*ID 42/ })
  fireEvent.click(first)
  fireEvent.click(second)
  expect(first.checked).toBe(false)
  expect(second.checked).toBe(true)

  fireEvent.change(screen.getByLabelText('Chat type'), { target: { value: 'group' } })
  fireEvent.change(screen.getByLabelText('Search chats by name'), { target: { value: '周末' } })
  expect(screen.queryByRole('radio', { name: /Alex.*ID 42/ })).toBeNull()
  expect(screen.getByText('Alex · Direct chat · ID 42')).toBeTruthy()
  expect(exportButton().disabled).toBe(false)
  const group = screen.getByRole('radio', { name: /周末群聊.*Group chat/ })
  fireEvent.click(group)

  fireEvent.change(screen.getByLabelText('Search chats by name'), { target: { value: '' } })
  fireEvent.change(screen.getByLabelText('Chat type'), { target: { value: 'all' } })
  expect(screen.getAllByRole('radio', { checked: true })).toEqual([group])
  expect(fetchMock).toHaveBeenCalledTimes(1)
})
