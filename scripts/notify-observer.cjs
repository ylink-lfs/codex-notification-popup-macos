'use strict'
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const http = require('node:http')
const {execFile} = require('node:child_process')
const WebSocket = require('ws')

const root = process.env.CODEX_HOME || path.join(os.homedir(), '.codex')
const delays = [2, 10, 60]

function errorKind(error) {
  const info = error?.codexErrorInfo
  const code = typeof info === 'string' ? info : Object.keys(info || {})[0]
  const message = error?.message || ''
  const excluded = /rate.?limit|quota|credit|billing|usage.?limit|auth|overload|payment|context.?window|bad.?request|invalid|cancel|interrupted by user|sandbox|\b[45]\d\d\b/i
  if (excluded.test(JSON.stringify(info) + ' ' + message)) return 'unavailable'
  if (code && !['other', 'responseStreamDisconnected', 'httpConnectionFailed',
                'responseStreamConnectionFailed', 'responseTooManyFailedAttempts'].includes(code)) return 'unclassified'
  if (code === 'responseStreamDisconnected' ||
      /stream closed before response\.completed|connection (reset|timed out)|temporary failure in name resolution|EAI_AGAIN|socket hang up|websocket.*(?:closed|disconnect)|network is unreachable|stream idle timeout|timed out waiting for.*stream/i.test(message)) return 'network'
  return 'unclassified'
}

function parentOf(thread) {
  return thread.parentThreadId || thread.source?.subAgent?.thread_spawn?.parent_thread_id
}

function budget(file) {
  try {
    const {count, at} = JSON.parse(fs.readFileSync(file, 'utf8'))
    if (Number.isInteger(count) && count >= 0 && Number.isFinite(at))
      return Date.now() - at > 600000 ? 0 : count
  } catch (e) {
    if (e.code === 'ENOENT') return 0
  }
  return delays.length
}

function deliver(kind, cwd, detail = '') {
  execFile('/bin/bash', [path.join(__dirname, 'notify-pretty.sh'), kind, cwd, detail],
    err => { if (err) console.error('Notification sender failed', err.code) })
}

class Observer {
  constructor(call, notify, stateDir) {
    this.call = call
    this.notify = notify
    this.stateDir = stateDir
    this.threads = new Map()
    this.canRecover = false
  }

  forget(id) {
    const t = this.threads.get(id)
    if (!t) return
    clearTimeout(t.retry)
    clearTimeout(t.finish)
    this.threads.delete(id)
    this.recheck(t.parent)
  }

  async track(id, existing = false) {
    if (this.threads.has(id)) return
    const t = {id, flags: [], status: 'unknown'}
    this.threads.set(id, t)
    try {
      const {thread: meta} = await this.call('thread/read', {threadId: id})
      if (this.threads.get(id) !== t) return
      if (meta.ephemeral || meta.source === 'exec' || meta.status.type === 'notLoaded') return this.forget(id)
      t.cwd = meta.cwd
      t.session = meta.sessionId || id
      t.parent = parentOf(meta)
      t.child = Boolean(t.parent || meta.source?.subAgent)
      this.status(t, meta.status, existing)
    } catch (e) {
      this.forget(id)
      throw e
    }
  }

  async event(method, params) {
    const id = params.threadId || params.thread?.id
    if (!id) return
    if (method === 'thread/closed' || params.status?.type === 'notLoaded') return this.forget(id)
    if (method === 'thread/started') return this.track(id, true)
    if (method === 'thread/status/changed') {
      await this.track(id, true)
      const t = this.threads.get(id)
      if (t) this.status(t, params.status)
    }
    if (method === 'thread/goal/updated' || method === 'thread/goal/cleared') this.recheck(id)
  }

  status(t, status, existing = false) {
    const flags = status.activeFlags || []
    for (const flag of flags) {
      if (!t.flags.includes(flag) && ['waitingOnApproval','waitingOnUserInput'].includes(flag))
        this.notify(flag === 'waitingOnApproval' ? 'permission' : 'input', t.cwd)
    }
    t.flags = flags
    if (t.status === status.type) return
    t.generation = (t.generation || 0) + 1
    t.status = status.type
    clearTimeout(t.retry)
    clearTimeout(t.finish)
    t.candidate = false
    if (t.status === 'active') t.seenActive = true
    this.recheck(t.parent)
    if (existing || t.child || !t.seenActive) return
    if (t.status === 'idle') {
      t.candidate = true
      this.recheck(t.id)
    } else if (t.status === 'systemError') {
      this.failed(t).catch(() => {
        if (this.current(t, 'systemError')) this.notify('apierror', t.cwd, 'Recovery unavailable. Check the session.')
      })
    }
  }

  current(t, status) {
    return this.threads.get(t.id) === t && t.status === status
  }

  busy(id) {
    for (const t of this.threads.values())
      if (t.parent === id && (t.status === 'active' || this.busy(t.id))) return true
    return false
  }

  recheck(id) {
    const t = this.threads.get(id)
    if (!t) return
    if (t.parent) return this.recheck(t.parent)
    if (!t.candidate) return
    clearTimeout(t.finish)
    if (this.busy(id)) return
    // A child finishing can wake the lead on the next event loop iteration.
    t.finish = setTimeout(() => this.complete(t), 600)
  }

  async latest(id) {
    const turns = await this.call('thread/turns/list', {threadId: id, limit: 1, itemsView: 'notLoaded'})
    return turns.data[0]
  }

  async complete(t) {
    const pending = t.finish
    try {
      const turn = await this.latest(t.id)
      if (turn?.status !== 'completed') return
      const {goal} = await this.call('thread/goal/get', {threadId: t.id})
      if (goal?.status === 'active') return
    } catch {
      console.error('Completion state incomplete, using observed idle transition')
    }
    if (pending !== t.finish || !this.current(t, 'idle') || !t.candidate || this.busy(t.id)) return
    t.candidate = false
    this.notify('stop', t.cwd)
  }

  async failed(t) {
    const generation = t.generation
    let turn = await this.latest(t.id)
    // systemError can precede the stored failed turn. During that gap the API
    // reported 'interrupted' even when the transport had exhausted its retries.
    if (turn?.status !== 'failed') {
      await new Promise(resolve => setTimeout(resolve, 150))
      if (generation !== t.generation || !this.current(t, 'systemError')) return
      turn = await this.latest(t.id)
    }
    if (generation !== t.generation || !this.current(t, 'systemError') || turn?.status !== 'failed') return
    const reason = errorKind(turn.error)
    const file = path.join(this.stateDir, encodeURIComponent(t.session) + '.json')
    const count = budget(file)
    let note
    if (reason !== 'network') note = 'API failure. Automatic recovery skipped.'
    else if (!this.canRecover) note = 'Network failure. Recovery unavailable.'
    else if (count >= delays.length) note = 'Network failure. Recovery exhausted (3/3). Continue manually.'
    else {
      note = 'Network failure. Recovery ' + (count + 1) + '/3 in ' + delays[count] + 's.'
      const failedId = turn.id
      t.retry = setTimeout(() => {
        this.resume(t, failedId, file, count).catch(async () => {
          const latest = await this.latest(t.id).catch(() => null)
          if (this.current(t, 'systemError') && (!latest || latest.id === failedId))
            this.notify('apierror', t.cwd, 'Recovery unconfirmed. Check the session.')
        })
      }, delays[count] * 1000)
    }
    this.notify('apierror', t.cwd, note)
  }

  async resume(t, turnId, file, count) {
    const threadId = t.id
    if (!this.current(t, 'systemError')) return
    const {thread: meta} = await this.call('thread/read', {threadId})
    if (meta.status.type !== 'systemError' || (meta.sessionId || threadId) !== t.session) return
    const last = await this.latest(threadId)
    if (!this.current(t, 'systemError') || last?.id !== turnId || last.status !== 'failed' ||
        t.flags.length || !this.canRecover) return
    const used = budget(file)
    if (used !== count && used !== 0) return
    count = used
    fs.writeFileSync(file, JSON.stringify({count: count + 1, at: Date.now()}), {mode: 0o600})
    const text = 'The previous response was interrupted by a network failure. Inspect the current progress and reconcile any uncertain tool side effects. Continue the remaining work without repeating completed actions. (auto-continue ' + (count + 1) + '/3)'
    await this.call('turn/start', {threadId, input: [{type: 'text', text}]})
  }

  close() {
    this.canRecover = false
    for (const t of this.threads.values()) {
      clearTimeout(t.finish)
      clearTimeout(t.retry)
    }
    this.threads.clear()
  }
}

// A fresh daemon attributes later CLI threads to its first initialized client.
// Use the writer directory only as a startup signal, never as proof of ownership.
function afterClient(start) {
  const socket = path.join(root, 'app-server-control/app-server-control.sock')
  const writers = path.join(root, 'thread-writer-locks')
  const server = fs.statSync(socket, {throwIfNoEntry: false})
  if (!server) {
    setTimeout(() => afterClient(start), 250)
    return
  }
  const ready = () => fs.statSync(writers, {throwIfNoEntry: false})?.mtimeMs >= server.mtimeMs
  if (ready()) return start()
  const watcher = fs.watch(fs.existsSync(writers) ? writers : root, check)
  const poll = setInterval(check, 1000)
  let done = false
  function check() {
    if (done) return
    if (!ready() && fs.statSync(socket, {throwIfNoEntry: false})?.ino === server.ino) return
    done = true
    watcher.close()
    clearInterval(poll)
    afterClient(start)
  }
  check()
}

function connect(stateDir, setObserver) {
  const socket = new WebSocket('ws+unix://' + path.join(root, 'app-server-control/app-server-control.sock') + ':/',
    {handshakeTimeout: 5000, perMessageDeflate: false})
  const requests = new Map()
  let sequence = 0
  function call(method, params = {}) {
    return new Promise((resolve, reject) => {
      if (socket.readyState !== WebSocket.OPEN) return reject(Error('disconnected'))
      const id = ++sequence
      const timer = setTimeout(() => {
        requests.delete(id)
        reject(Error('timeout'))
      }, 10000)
      requests.set(id, {resolve, reject, timer})
      socket.send(JSON.stringify({id, method, params}))
    })
  }
  const observer = new Observer(call, deliver, stateDir)
  let events = Promise.resolve()
  socket.on('message', bytes => {
    const {id, method, params, result, error} = JSON.parse(bytes)
    if (method) {
      if (id !== undefined) return
      events = events.then(() => observer.event(method, params)).catch(() => console.error('Event check failed', method))
      return
    }
    const req = requests.get(id)
    if (!req) return
    requests.delete(id)
    clearTimeout(req.timer)
    if (error) req.reject(Error(String(error.code)))
    else req.resolve(result)
  })
  socket.on('open', async () => {
    try {
      await call('initialize', {clientInfo: {name: 'codex_notify', version: '1'}, capabilities: {experimentalApi: true}})
      socket.send('{"method":"initialized"}')
      const {config} = await call('config/read')
      observer.canRecover = config.thread_unload_delay_secs === 0
      let cursor
      do {
        const page = await call('thread/loaded/list', {cursor})
        await Promise.allSettled(page.data.map(id => observer.track(id, true)))
        cursor = page.nextCursor
      } while (cursor)
      if (socket.readyState !== WebSocket.OPEN) return
      setObserver(observer)
      console.error('Connected. Recovery enabled:', observer.canRecover)
    } catch {
      socket.terminate()
    }
  })
  socket.on('error', () => socket.terminate())
  socket.on('close', () => {
    setObserver(null)
    observer.close()
    for (const req of requests.values()) {
      clearTimeout(req.timer)
      req.reject(Error('disconnected'))
    }
    setTimeout(() => afterClient(() => connect(stateDir, setObserver)), 1000)
  })
}

if (require.main === module) {
  const stateDir = path.join(root, 'notify-recovery')
  fs.mkdirSync(stateDir, {mode: 0o700, recursive: true})
  const endpoint = path.join(root, 'app-server-control/notify.sock')
  fs.mkdirSync(path.dirname(endpoint), {mode: 0o700, recursive: true})
  let observer
  const hook = http.createServer((req, res) => {
    const session = req.url.slice(1)
    const tracked = observer && [...observer.threads.values()].some(t => t.id === session || t.session === session)
    res.writeHead(tracked ? 204 : 404).end()
  })
  hook.once('error', err => {
    if (err.code !== 'EADDRINUSE') throw err
    // A second observer would duplicate recovery attempts. Only reclaim a stale socket.
    const probe = require('node:net').connect(endpoint, () => process.exit(1))
    probe.on('error', error => {
      if (error.code !== 'ECONNREFUSED') throw error
      fs.unlinkSync(endpoint)
      hook.listen(endpoint)
    })
  })
  hook.listen(endpoint, () => {
    fs.chmodSync(endpoint, 0o600)
    afterClient(() => connect(stateDir, value => { observer = value }))
  })
}
module.exports = {Observer, budget, errorKind}
