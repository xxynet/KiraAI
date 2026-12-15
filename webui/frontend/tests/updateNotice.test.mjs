import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

const source = readFileSync(new URL('../src/components/layout/AppHeader.vue', import.meta.url), 'utf8')
const closeReleases = source.match(/async function closeReleases\(\) \{[\s\S]*?\n\}/)[0]
const update = { previous_version: '1.0', current_version: '1.1', updated_at: '2026-01-01T00:00:00' }

for (const [scenario, notice, loading, error, expected] of [
  ['while loading', update, true, false, [update]],
  ['after loading', update, false, false, [update]],
  ['after a release error', update, false, true, []],
  ['without an update notice', null, false, false, []],
]) {
  test('closing releases ' + scenario, async () => {
    const seen = []
    const showReleases = { value: true }
    await runInNewContext('(' + closeReleases + ')()', {
      showReleases,
      notice: { value: notice },
      releasesLoading: { value: loading },
      releasesError: { value: error },
      markUpdateNoticeSeen: async payload => seen.push(payload),
    })
    assert.equal(showReleases.value, false)
    assert.deepEqual(seen, expected)
  })
}
