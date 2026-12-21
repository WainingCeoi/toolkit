import { expect, test } from 'bun:test'
import { supportsBun } from '../scripts/check-bun'

test('local Bun accepts newer stable 1.x releases from 1.4.5 onward', () => {
  expect(supportsBun('1.4.4')).toBe(false)
  expect(supportsBun('1.4.5')).toBe(true)
  expect(supportsBun('1.5.0')).toBe(true)
  expect(supportsBun('1.5.0-canary.1')).toBe(false)
  expect(supportsBun('2.0.0')).toBe(false)
})
