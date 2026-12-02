import { appendFileSync } from 'node:fs'
import process from 'node:process'

export default class VitestProgress {
  path = process.env.TOOLKIT_VITEST_PROGRESS

  write(event) {
    try {
      appendFileSync(this.path, JSON.stringify(event) + '\n')
    } catch {
      // Progress reporting must never change the test result.
    }
  }

  onTestRunStart(specifications) {
    if (this.path) this.write({ total: specifications.length })
  }

  onTestModuleEnd(module) {
    if (!this.path) return
    let tests = 0
    let failed = 0
    for (const test of module.children.allTests()) {
      const { state } = test.result()
      if (state !== 'pending') tests++
      if (state === 'failed') failed++
    }
    this.write({ file: module.relativeModuleId, tests, failed })
  }
}
