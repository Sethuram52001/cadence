import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

function phone() {
  const source = readFileSync('tools/iphone/Cadence Auth Check.js', 'utf8')
  const store = new Map()
  let next = 0
  const device = {
    Date: class extends Date {
      constructor() { super('2026-12-20T10:00:00Z') }
    },
    Keychain: {
      contains: key => store.has(key),
      get: key => store.get(key),
      set: (key, value) => store.set(key, value),
      remove: key => store.delete(key)
    },
    Request: class {
      constructor(url) { this.url = url }
      async loadString() {
        assert.equal(this.onRedirect(), null)
        this.response = {statusCode: 200}
        if (this.url.includes('/auth/v1/token?grant_type=')) {
          const input = JSON.parse(this.body)
          if (next) assert.equal(input.refresh_token, 'refresh-' + next)
          else assert.equal(input.password, 'test-password')
          next++
          return JSON.stringify({access_token: 'access-' + next, refresh_token: 'refresh-' + next})
        }
        assert.equal(this.headers.Authorization, 'Bearer access-' + next)
        assert.match([...store.values()].join(), new RegExp('refresh-' + next))
        if (this.url.endsWith('/list/cadence-briefs')) {
          const rows = JSON.parse(this.body).prefix === 'daily'
            ? [{id:'fixture', name:'2026-12-20.md'}] : []
          return JSON.stringify(rows)
        }
        assert.ok(this.url.endsWith('/authenticated/cadence-briefs/daily/2026-12-20.md'))
        return '# Technology Brief\n\nPrivate content'
      }
    },
    Alert: class {
      addTextField() {}
      addSecureTextField() {}
      addAction() {}
      addCancelAction() {}
      presentAlert() { return 0 }
      textFieldValue(i) { return ['myproject','sb_publishable_example','reader@example.org','test-password'][i] }
    },
    Script: {setShortcutOutput: value => { device.output = value }, complete() {}}
  }
  return {
    async run(inApp = false) {
      device.output = undefined
      await vm.runInNewContext('(async()=>{'+source+'})()', {...device, config:{runsInApp:inApp}})
      return device.output
    },
    async pickup(titles) {
      const code = readFileSync('tools/iphone/Cadence Notes.js', 'utf8')
      device.output = undefined
      await vm.runInNewContext('(async()=>{'+code+'})()', {
        ...device, config:{runsInApp:false}, args:{shortcutParameter:titles}
      })
      return JSON.parse(JSON.stringify(device.output))
    },
    store, device, exchanges: () => next
  }
}

test('one interactive login then two simulated Shortcut runs rotate credentials without exposing them', async () => {
  const p = phone()
  await p.run(true)
  for (let i = 0; i < 2; i++) {
    const output = await p.run()
    assert.equal(output, 'PASS renewed and read 2026-12-20.md at 2026-12-20T10:00:00.000Z')
    assert.doesNotMatch(output, /refresh-|access-|Private content|password/)
  }
  assert.equal(p.exchanges(), 3)
  assert.doesNotMatch([...p.store.values()].join(), /test-password|access-|refresh-1|refresh-2/)
})

test('forget removes the trial session without making a network request', async () => {
  const p = phone()
  await p.run(true)
  p.device.Alert.prototype.presentAlert = () => 1
  await p.run(true)
  assert.equal(p.store.size, 0)
  assert.equal(p.exchanges(), 1)
  assert.match(await p.run(), /^FAIL Keychain/)
})

test('failed renewal never exposes a response or silently prompts', async () => {
  const p = phone()
  await p.run(true)
  p.device.Request.prototype.loadString = async function () {
    this.response = {statusCode: 400}
    return 'private error details'
  }
  assert.match(await p.run(), /^FAIL renewal HTTP 400 at [0-9TZ:.-]+$/)
})

test('locked Keychain prevents any network request', async () => {
  const p = phone()
  p.device.Keychain.contains = () => { throw Error('device locked') }
  assert.match(await p.run(), /^FAIL Keychain at /)
  assert.equal(p.exchanges(), 0)
})

test('a failed new login cannot leave an old feed reporting success', async () => {
  const p = phone()
  await p.run(true)
  p.device.Alert.prototype.textFieldValue = () => 'invalid project'
  await p.run(true)
  assert.match(await p.run(), /^FAIL Keychain/)
  assert.equal(p.exchanges(), 1)
})

test('interrupted credential replacement requests fresh sign-in', async () => {
  const p = phone()
  await p.run(true)
  p.device.Keychain.set = () => { throw Error('cannot save') }
  assert.match(await p.run(), /^FAIL Keychain save.*sign in again/)
  assert.equal(p.exchanges(), 2)
})

test('Notes pickup reuses the session and returns dated Markdown only', async () => {
  const p = phone()
  await p.run(true)
  assert.deepEqual(await p.pickup('Cadence\n'), {
    briefs: ['Technology Brief 2026-12-20\n\nPrivate content']
  })
})

test('replaying with existing Notes titles skips previously created briefs', async () => {
  const p = phone()
  await p.run(true)
  assert.deepEqual(await p.pickup('Cadence\nTechnology Brief 2026-12-20'), {briefs:[]})
})

test('catch-up reads later pages and keeps three missing briefs with their links in order', async () => {
  const p = phone()
  await p.run(true)
  const original = p.device.Request.prototype.loadString
  p.device.Request.prototype.loadString = async function () {
    if (this.url.includes('/auth/')) return original.call(this)
    this.response = {statusCode:200}
    if (this.url.endsWith('/list/cadence-briefs')) {
      const {prefix,offset,sortBy} = JSON.parse(this.body)
      if (prefix === 'weekly') return '[]'
      assert.equal(sortBy.order, 'asc')
      const row = day => ({id:day, name:'2026-12-'+day+'.md'})
      if (!offset) return JSON.stringify([...Array(49).fill({id:null,name:'folder'}),row(20)])
      assert.equal(offset, 50)
      return JSON.stringify([row(20),row(21),row(22)])
    }
    return '# Technology Brief\n\n[Source](https://example.org/article)'
  }
  assert.deepEqual((await p.pickup('Cadence')).briefs, [20,21,22].map(day =>
    'Technology Brief 2026-12-' + day + '\n\n[Source](https://example.org/article)'))
})

test('missing title input stops before exchanging the reader session', async () => {
  const p = phone()
  await p.run(true)
  await assert.rejects(p.pickup(undefined), /Notes titles/)
  assert.equal(p.exchanges(), 1)
})

test('expired login returns no note or server details', async () => {
  const p = phone()
  await p.run(true)
  p.device.Request.prototype.loadString = async function () {
    this.response = {statusCode:400}
    return 'private details'
  }
  await assert.rejects(p.pickup('Cadence'), /^Error: Cadence stopped during renewal HTTP 400$/)
  assert.equal(p.device.output, undefined)
})

test('Saturday daily and weekly titles are independent and share one Notes pickup', async () => {
  const p = phone()
  await p.run(true)
  const original = p.device.Request.prototype.loadString
  const downloaded = []
  p.device.Request.prototype.loadString = async function () {
    if (this.url.includes('/auth/')) return original.call(this)
    this.response = {statusCode:200}
    if (this.url.endsWith('/list/cadence-briefs')) {
      return JSON.stringify([{id:'fixture', name:'2027-01-02.md'}])
    }
    downloaded.push(this.url.split('/').slice(-2).join('/'))
    return this.url.includes('/weekly/')
      ? '# Weekly Engineering Reads\n\n[Engineering article](https://example.org/article)'
      : '# Technology Brief\n\nA daily story'
  }
  assert.deepEqual(await p.pickup('Cadence\nTechnology Brief 2027-01-02'), {
    briefs: ['Weekly Engineering Reads 2027-01-02\n\n[Engineering article](https://example.org/article)']
  })
  assert.deepEqual(await p.pickup('Cadence\nWeekly Engineering Reads 2027-01-02'), {
    briefs: ['Technology Brief 2027-01-02\n\nA daily story']
  })
  assert.deepEqual(downloaded, ['weekly/2027-01-02.md', 'daily/2027-01-02.md'])
})

test('a broken weekly file preserves daily pickup and reports only the failed stage', async () => {
  const p = phone()
  await p.run(true)
  const original = p.device.Request.prototype.loadString
  p.device.Request.prototype.loadString = async function () {
    if (this.url.includes('/auth/')) return original.call(this)
    this.response = {statusCode:200}
    if (this.url.endsWith('/list/cadence-briefs')) {
      return JSON.stringify([{id:'fixture', name:'2027-01-02.md'}])
    }
    return this.url.includes('/weekly/') ? 'private response' : '# Technology Brief\n\nDaily story'
  }
  assert.deepEqual(await p.pickup('Cadence'), {
    briefs: ['Technology Brief 2027-01-02\n\nDaily story'],
    warnings: ['download weekly']
  })
  await assert.rejects(p.pickup('Cadence\nTechnology Brief 2027-01-02'),
    /^Error: Cadence stopped during download weekly$/)
})

test('a failed daily listing still returns weekly reads and retries the daily edition on replay', async () => {
  const p = phone()
  await p.run(true)
  const original = p.device.Request.prototype.loadString
  let unavailable = true
  p.device.Request.prototype.loadString = async function () {
    if (this.url.includes('/auth/')) return original.call(this)
    this.response = {statusCode:200}
    if (this.url.endsWith('/list/cadence-briefs')) {
      if (JSON.parse(this.body).prefix === 'daily' && unavailable) {
        this.response.statusCode = 503
        return 'private server details'
      }
      return JSON.stringify([{id:'fixture', name:'2027-01-02.md'}])
    }
    return this.url.includes('/weekly/') ? '# Weekly Engineering Reads\n\nWeekly story'
      : '# Technology Brief\n\nDaily story'
  }
  assert.deepEqual(await p.pickup('Cadence'), {
    briefs: ['Weekly Engineering Reads 2027-01-02\n\nWeekly story'],
    warnings: ['list daily HTTP 503']
  })
  unavailable = false
  assert.deepEqual(await p.pickup('Cadence\nWeekly Engineering Reads 2027-01-02'), {
    briefs: ['Technology Brief 2027-01-02\n\nDaily story']
  })
})
