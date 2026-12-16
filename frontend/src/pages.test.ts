import { afterAll, beforeAll, expect, test } from 'bun:test'
import { mkdtempDisposableSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { PAGES } from './pages'

const project = mkdtempDisposableSync(join(tmpdir(), 'toolkit-build-'))
const dist = (name: string) => Bun.file(join(project.path, 'dist', name))
afterAll(() => project.remove())

beforeAll(async () => {
  const root = join(import.meta.dir, '..')
  await Bun.$`cp -R src scripts index.html package.json bunfig.toml tsconfig*.json ${project.path}`.cwd(root)
  await Bun.$`ln -s ${root}/node_modules ${project.path}/node_modules`
  await Bun.write(dist('obsolete.js'), 'old build')
  await Bun.$`NODE_ENV=production bun run build`.cwd(project.path).quiet()
})

test('the production build loads tool pages on demand', async () => {
  const html = await dist('index.html').text()
  const [, entry] = html.match(/<script[^>]+src="([^"]+\.js)"/)!
  const imports = new Bun.Transpiler().scanImports(await dist(entry).text())
  const pages = new Set(imports.filter(i => i.kind === 'dynamic-import').map(i => i.path))
  expect(pages.size).toBeGreaterThanOrEqual(Object.keys(PAGES).length)
})

test('a rebuild removes assets from the previous build', async () => {
  expect(await dist('obsolete.js').exists()).toBe(false)
})
