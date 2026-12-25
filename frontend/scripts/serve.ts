import { parseArgs } from 'node:util'

function port(value: string) {
  if (!/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 65535) {
    throw new Error(`Invalid port: ${value}`)
  }
  return Number(value)
}

const [mode, ...args] = Bun.argv.slice(2)
if (mode !== 'dev' && mode !== 'preview') throw new Error('Expected dev or preview.')
const { values } = parseArgs({ args, options: {
  port: { type: 'string', default: '5173' },
  'api-port': { type: 'string', default: '8000' },
} })
const webPort = port(values.port)
const apiPort = port(values['api-port'])
if (webPort === apiPort) throw new Error('Frontend and API ports must be different.')
const preview = mode === 'preview'
if (preview && !await Bun.file('dist/index.html').exists()) {
  throw new Error('Run bun run build before preview.')
}

function endToEnd(source: Headers) {
  const headers = new Headers(source)
  for (const name of (headers.get('connection') || '').split(',')) {
    if (name.trim()) headers.delete(name.trim())
  }
  for (const name of ['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
    'te', 'trailer', 'transfer-encoding', 'upgrade']) headers.delete(name)
  return headers
}

async function proxy(request: Request, url: URL) {
  const headers = endToEnd(request.headers)
  for (const name of ['host', 'forwarded', 'x-forwarded-host', 'x-forwarded-proto', 'x-forwarded-for']) headers.delete(name)
  try {
    const response = await fetch(`http://127.0.0.1:${apiPort}${url.pathname}${url.search}`, {
      method: request.method, headers, body: request.body, signal: request.signal,
      redirect: 'manual', proxy: false, decompress: false, timeout: false,
    })
    return new Response(response.body, { status: response.status, headers: endToEnd(response.headers) })
  } catch {
    return new Response('API unavailable', { status: 502 })
  }
}

const server = Bun.serve({
  hostname: '127.0.0.1',
  port: webPort,
  reusePort: false,
  development: preview ? false : { hmr: true, chromeDevToolsAutomaticWorkspaceFolders: false },
  // Allow multipart framing around the API's 512 MiB upload limit.
  maxRequestBodySize: 513 * 1024 ** 2,
  routes: preview ? undefined : { '/': (await import('../index.html')).default },
  async fetch(request, server) {
    const url = new URL(request.url)
    if (!['localhost', '127.0.0.1'].includes(url.hostname)) return new Response(null, { status: 403 })
    if (url.pathname === '/api' || url.pathname.startsWith('/api/')) {
      // Job event streams can remain open throughout a long conversion.
      server.timeout(request, 0)
      return proxy(request, url)
    }
    if (preview && (request.method === 'GET' || request.method === 'HEAD')) {
      // Hash routing only needs the entry page and its top-level build assets.
      const path = url.pathname === '/' ? '/index.html' : url.pathname
      if (/^\/[\w.-]+\.(?:html|css|js)$/.test(path)) {
        const file = Bun.file('dist' + path)
        if (await file.exists()) return new Response(file)
      }
    }
    return new Response(null, { status: 404 })
  },
})
console.log(`Toolkit ${mode}: ${server.url}`)
