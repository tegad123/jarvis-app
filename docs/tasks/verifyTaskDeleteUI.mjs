/**
 * Task actions in a real browser: Complete, Assign to, Archive and Delete on
 * every row; Delete asks first; Cancel changes nothing; a confirmed delete
 * leaves the list with a Restore notice; Recently deleted lists it with who
 * deleted it and restores it. A member gets Delete only on a task they added.
 *
 * Each person is a session cookie file (name=value) for the tenant at --base,
 * which must be a scratch tenant: this creates, deletes and restores tasks.
 * Every check is confirmed against the API, not only the screen.
 *
 * Run:  node docs/tasks/verifyTaskDeleteUI.mjs --base http://127.0.0.1:8850 \
 *         --owner cookie-owner.txt --member cookie-max.txt --member-key max
 */
import { chromium } from '/usr/local/lib/hermes-agent/node_modules/playwright/index.mjs'
import { readFileSync, mkdirSync } from 'node:fs'

const arg = (n, d) => {
  const i = process.argv.indexOf(n)
  return i > -1 ? process.argv[i + 1] : d
}
const BASE = arg('--base', 'http://127.0.0.1:8850')
const OWNER = readFileSync(arg('--owner'), 'utf8').trim()
const MEMBER = readFileSync(arg('--member'), 'utf8').trim()
const MEMBER_KEY = arg('--member-key', 'max')
const SHOTS = new URL('./vis/', import.meta.url).pathname
mkdirSync(SHOTS, { recursive: true })

const ok = []
const ck = (n, c, x = '') => {
  console.log(`  ${c ? 'PASS' : 'FAIL'}  ${n}${x && !c ? ' — ' + x : ''}`)
  ok.push(!!c)
}

async function api(cookie, method, path, body) {
  const r = await fetch(BASE + path, {
    method,
    headers: { Cookie: cookie, Origin: BASE, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  return { status: r.status, body: await r.json().catch(() => null) }
}

async function open(cookie) {
  const browser = await chromium.launch()
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const [name, ...rest] = cookie.split('=')
  await ctx.addCookies([{ name, value: rest.join('='), url: BASE }])
  const page = await ctx.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1500)
  await page.locator('nav').getByRole('button', { name: 'Tasks', exact: true }).click()
  await page.waitForTimeout(1500)
  return { browser, page, errors }
}

const stamp = Date.now().toString(36)
const title = `UI delete check ${stamp}`
const theirs = `UI owner task ${stamp}`
const mine = `UI member task ${stamp}`
const made = await api(OWNER, 'POST', '/api/tasks', { title, assignee: MEMBER_KEY })
const madeTheirs = await api(OWNER, 'POST', '/api/tasks', { title: theirs, assignee: MEMBER_KEY })
const madeMine = await api(MEMBER, 'POST', '/api/tasks', { title: mine, assignee: MEMBER_KEY })
const id = made.body?.task?.task_id
ck('setup: three tasks created through the API', made.status === 201 && madeTheirs.status === 201 && madeMine.status === 201)
const deletedIds = async (cookie) => new Set(((await api(cookie, 'GET', '/api/tasks/deleted')).body?.tasks ?? []).map((t) => t.task_id))

// ── the owner ──
{
  const { browser, page, errors } = await open(OWNER)
  const row = page.locator('li').filter({ hasText: title })
  ck('the row is on the list', (await row.count()) === 1)
  ck('the row has Complete, Assign to, Archive and Delete',
    (await row.getByRole('button', { name: 'Complete', exact: true }).count()) === 1 &&
      (await row.getByLabel('Assign to').count()) === 1 &&
      (await row.getByRole('button', { name: 'Archive', exact: true }).count()) === 1 &&
      (await row.getByRole('button', { name: 'Delete', exact: true }).count()) === 1)

  await row.getByRole('button', { name: 'Delete', exact: true }).click()
  const prompt = row.getByRole('alertdialog')
  ck('Delete asks first', (await prompt.count()) === 1 && (await prompt.innerText()).includes('Delete this task?'))
  await page.screenshot({ path: `${SHOTS}task-delete-confirm-1280.png` })
  await prompt.getByRole('button', { name: 'Cancel' }).click()
  await page.waitForTimeout(800)
  ck('Cancel: the row stays and the task is not deleted',
    (await row.count()) === 1 && !(await deletedIds(OWNER)).has(id))

  await row.getByRole('button', { name: 'Delete', exact: true }).click()
  await row.getByRole('alertdialog').getByRole('button', { name: 'Delete', exact: true }).click()
  await page.waitForTimeout(1500)
  const notice = page.getByRole('status').filter({ hasText: 'Deleted' })
  ck('confirmed: the row leaves the list and a Restore notice shows',
    (await page.locator('li').filter({ hasText: title }).count()) === 0 && (await notice.count()) === 1)
  ck('the API agrees: it is in Recently deleted and off GET /api/tasks',
    (await deletedIds(OWNER)).has(id) &&
      !((await api(OWNER, 'GET', '/api/tasks')).body?.tasks ?? []).some((t) => t.task_id === id))
  await page.screenshot({ path: `${SHOTS}task-deleted-notice-1280.png` })

  await page.getByRole('button', { name: 'Recently deleted' }).click()
  await page.waitForTimeout(1200)
  const gone = page.getByRole('region', { name: 'Recently deleted' }).locator('li').filter({ hasText: title })
  ck('Recently deleted lists it with who deleted it', (await gone.count()) === 1 && (await gone.innerText()).includes('Deleted by'))
  await page.screenshot({ path: `${SHOTS}task-recently-deleted-1280.png` })
  await gone.getByRole('button', { name: 'Restore' }).click()
  await page.waitForTimeout(1500)
  await page.getByRole('button', { name: 'Back to tasks' }).click()
  await page.waitForTimeout(1200)
  ck('Restore: back on the list, and off Recently deleted in the API',
    (await page.locator('li').filter({ hasText: title }).count()) === 1 && !(await deletedIds(OWNER)).has(id))
  ck('no page errors (owner)', errors.length === 0, errors[0])
  await browser.close()
}

// ── the member ──
{
  const { browser, page, errors } = await open(MEMBER)
  const other = page.locator('li').filter({ hasText: theirs })
  const own = page.locator('li').filter({ hasText: mine })
  ck('member: Complete and Assign to on the owner\'s task (team edits), but no Delete',
    (await other.getByRole('button', { name: 'Complete', exact: true }).count()) === 1 &&
      (await other.getByLabel('Assign to').count()) === 1 &&
      (await other.getByRole('button', { name: 'Delete', exact: true }).count()) === 0)
  ck('member: Delete on the task they added', (await own.getByRole('button', { name: 'Delete', exact: true }).count()) === 1)
  await page.screenshot({ path: `${SHOTS}task-actions-member-1280.png` })
  ck('no page errors (member)', errors.length === 0, errors[0])
  await browser.close()
}

for (const t of [id, madeTheirs.body?.task?.task_id, madeMine.body?.task?.task_id]) {
  if (t) await api(OWNER, 'POST', `/api/tasks/${t}/archive`)
}
console.log(`\n${ok.filter(Boolean).length}/${ok.length} passed`)
process.exit(ok.every(Boolean) ? 0 : 1)
