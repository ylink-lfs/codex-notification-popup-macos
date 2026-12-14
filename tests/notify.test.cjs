const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {Observer, errorKind} = require('../scripts/notify-observer.cjs')

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'notify-'))
  const notices = []
  const starts = []
  const threads = {}
  function add(id, parent) {
    threads[id] = {id, cwd: '/same', sessionId: id, parentThreadId: parent,
      status: {type: 'active'}, turn: {id: 'test', status: 'completed'}}
  }
  async function call(method, {threadId, input}) {
    const th = threads[threadId]
    switch (method) {
      case 'thread/read': return {thread: th}
      case 'thread/goal/get': return {goal: th.goal}
      case 'thread/turns/list': return {data: [th.turn]}
      case 'turn/start': return starts.push({threadId, input})
      default: throw Error(method)
    }
  }
  function create() {
    const observer = new Observer(call, kind => notices.push(kind), dir)
    observer.canRecover = true
    return observer
  }
  let observer = create()
  t.mock.timers.enable({apis: ['setTimeout', 'Date'], now: 1000000})
  t.after(() => { observer.close(); fs.rmSync(dir, {recursive: true}) })
  async function tick(ms) {
    t.mock.timers.tick(ms)
    await new Promise(resolve => setImmediate(resolve))
  }
  async function status(id, type, ...activeFlags) {
    threads[id].status = {type, activeFlags}
    await observer.event('thread/status/changed', {threadId: id, status: threads[id].status})
    await tick(0)
  }
  async function fail(id) {
    await status(id, 'active')
    threads[id].turn = {id: 'failed', status: 'failed', error: {message: 'stream closed before response.completed'}}
    await status(id, 'systemError')
  }
  add('lead')
  return {tick, status, fail, notices, starts, threads, add, observer,
    reconnect() {observer.close(); observer = create()}}
}

test('nested handoff waits for the last active child and a waking lead', async t => {
  const f = fixture(t)
  f.add('child', 'lead')
  f.add('reviewer', 'child')
  for (const id of Object.keys(f.threads)) await f.status(id, 'active')
  await f.status('lead', 'idle')
  await f.status('child', 'idle')
  await f.tick(900)
  await f.status('reviewer', 'idle')
  await f.tick(200)
  await f.status('lead', 'active')
  await f.tick(900)
  assert.deepEqual(f.notices, [])
  await f.status('lead', 'idle')
  await f.tick(900)
  assert.deepEqual(f.notices, ['stop'])
})

test('active goal suppresses completion while structured decisions remain audible', async t => {
  const f = fixture(t)
  f.threads.lead.goal = {status: 'active'}
  await f.status('lead', 'active', 'waitingOnUserInput')
  await f.status('lead', 'active', 'waitingOnUserInput')
  await f.status('lead', 'active')
  await f.status('lead', 'active', 'waitingOnApproval')
  await f.status('lead', 'idle')
  await f.tick(1000)
  assert.deepEqual(f.notices, ['input', 'permission'])
  f.threads.lead.goal = {status:'complete'}
  await f.observer.event('thread/goal/updated', {threadId:'lead'})
  await f.tick(1000)
  assert.deepEqual(f.notices, ['input', 'permission', 'stop'])
})

test('failed turns share a persistent session budget and reset only after ten quiet minutes', async t => {
  const f = fixture(t)
  for (const [index, delay] of [2000, 10000, 60000].entries()) {
    await f.fail('lead')
    await f.tick(delay - 1)
    assert.equal(f.starts.length, index)
    await f.tick(1)
    assert.equal(f.starts.length, index + 1)
    f.reconnect()
  }
  await f.fail('lead')
  await f.tick(600000)
  assert.equal(f.starts.length, 3)
  await f.tick(1)
  await f.fail('lead')
  await f.tick(2000)
  assert.equal(f.starts.length, 4)
  assert.equal(f.notices.length, 5)
})

test('closure, changed turn and loss of observer cancel recovery', async t => {
  const f = fixture(t)
  await f.fail('lead')
  await f.observer.event('thread/closed', {threadId:'lead'})
  await f.tick(3000)
  await f.fail('lead')
  f.threads.lead.turn.id = 'newer'
  await f.tick(3000)
  await f.fail('lead')
  f.reconnect()
  await f.tick(3000)
  assert.equal(f.starts.length, 0)
})

test('unverified ownership and non-network errors never start a continuation', async t => {
  const f = fixture(t)
  f.observer.canRecover = false
  await f.fail('lead')
  await f.tick(4000)
  assert.equal(f.starts.length, 0)
  for (const message of ['quota exceeded', 'rate_limit', 'overloaded', 'HTTP 503', 'unauthorized', 'unknown'])
    assert.notEqual(errorKind({message}), 'network')
  assert.notEqual(errorKind({message:'connection reset',codexErrorInfo:'usageLimitExceeded'}), 'network')
})

test('same project, distinct sessions, one interrupted and one completed', async t => {
  const f = fixture(t)
  f.add('second')
  for (const id of ['lead','second']) await f.status(id, 'active')
  f.threads.lead.turn.status = 'interrupted'
  await f.status('lead', 'idle')
  await f.status('second', 'idle')
  await f.tick(800)
  assert.deepEqual(f.notices, ['stop'])
})

test('a late failure record is rechecked without recovering a genuine interruption', async t => {
  const f = fixture(t)
  f.add('cancelled')
  for (const id of ['lead','cancelled']) {
    await f.status(id, 'active')
    f.threads[id].turn = {id, status: 'interrupted'}
    await f.status(id, 'systemError')
  }
  f.threads.lead.turn = {id: 'lead', status: 'failed', error: {message: 'connection reset'}}
  await f.tick(200)
  await f.tick(2000)
  assert.deepEqual(f.starts.map(x => x.threadId), ['lead'])
  assert.deepEqual(f.notices, ['apierror'])
})
