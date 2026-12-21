import { engines } from '../package.json'

export function supportsBun(version: string) {
  return Bun.semver.satisfies(version, engines.bun)
}

if (import.meta.main && !supportsBun(Bun.version)) {
  console.error(`Found Bun ${Bun.version} on PATH. Use Bun ${engines.bun}. See docs/getting-started.md.`)
  process.exit(1)
}
