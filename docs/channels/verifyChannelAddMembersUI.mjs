/**
 * Add members from inside a channel, in a real browser.
 *
 *   - an admin who did not open the channel gets Add members in its header;
 *     the picker lists everyone, people already in it marked Added and not
 *     pressable; picking someone adds them (confirmed against the API)
 *   - the person added gets the channel in their sidebar without reloading
 *   - a member gets no Add members and no Add someone, and the API refuses
 *     their add with 403 from their own signed-in browser
 *   - the create-channel step is unchanged: Add someone's list and Done,
 *     with nobody shown as Added
 *
 * Each person is a session cookie file (name=value) for the tenant at --base,
 * which must be a scratch tenant: this creates channels and adds people.
 *
 * Run:  node docs/channels/verifyChannelAddMembersUI.mjs --base http://127.0.0.1:8850 \
 *         --owner cookie-owner.txt --admin cookie-casey.txt --member cookie-max.txt \
 *         --member-key max --member-name Max --owner-name Jordan
 */
import { chromium } from '/usr/local/lib/hermes-agent/node_modules/playwright/index.mjs'
import { readFileSync, mkdirSync } from 'node:fs'

const arg = (n, d) => {
  const i = process.argv.indexOf(n)
  return i > -1 ? process.argv[i + 1] : d
}
const BASE = arg('--base', 'http://127.0.0.1:8850')
if (BASE.endsWith(':8700')) throw new Error('REFUSING to run against the live app on :8700')
const OWNER = readFileSync(arg('--owner'), 'utf8').trim()
const ADMIN = readFileSync(arg('--admin'), 'utf8').trim()
const MEMBER = readFileSync(arg('--member'), 'utf8').trim()
const MEMBER_KEY = arg('--member-key', 'max')
const MEMBER_NAME = arg('--member-name', 'Max')
const OWNER_NAME = arg('--owner-name', 'Jordan')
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
const memberKeys = async (tid) =>
  ((await api(OWNER, 'GET', `/api/threads/${tid}/members`)).body?.members ?? []).map((m) => m.person_key)

async function open(cookie, width = 1280) {
  const browser = await chromium.launch()
  const ctx = await browser.newContext({ viewport: { width, height: 860 } })
  const [name, ...rest] = cookie.split('=')
  await ctx.addCookies([{ name, value: rest.join('='), url: BASE }])
  const page = await ctx.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1200)
  return { browser, page, errors }
}
const row = (page, name) => page.locator('nav').getByRole('button', { name: new RegExp(`^${name}`) }).first()
const sheet = (page) => page.getByRole('dialog', { name: 'Members' })
const pick = (page, who) => sheet(page).locator('li button').filter({ hasText: who })

const stamp = Date.now().toString(36)
const name = `Alder ${stamp}`
const made = await api(OWNER, 'POST', '/api/threads', { name })
const tid = made.body?.thread?.thread_id
ck('setup: the owner opens a channel through the API', made.status === 201 && !!tid)

// ── the member, before ──
const member = await open(MEMBER)
ck(`${MEMBER_NAME} does not have the channel before being added`, (await row(member.page, name).count()) === 0)

// ── an admin who did not open it ──
{
  const { browser, page, errors } = await open(ADMIN)
  await row(page, name).click()
  await page.waitForTimeout(800)
  const add = page.locator('header').getByRole('button', { name: 'Add members' })
  ck('the admin sees Add members in the channel header', (await add.count()) === 1)
  await page.screenshot({ path: `${SHOTS}add-members-1-admin-header.png` })

  await add.click()
  await page.waitForTimeout(400)
  ck('it opens the members picker straight away', (await pick(page, MEMBER_NAME).count()) === 1)
  const ownerRow = pick(page, OWNER_NAME)
  ck(`${OWNER_NAME}, already in the channel, is listed as Added and cannot be pressed`,
    (await ownerRow.count()) === 1 && (await ownerRow.textContent()).includes('Added') && (await ownerRow.isDisabled()))
  await page.screenshot({ path: `${SHOTS}add-members-2-picker.png` })

  await pick(page, MEMBER_NAME).click()
  await page.waitForTimeout(800)
  const maxRow = pick(page, MEMBER_NAME)
  ck(`after picking ${MEMBER_NAME}, the row turns to Added and is disabled`,
    (await maxRow.textContent()).includes('Added') && (await maxRow.isDisabled()))
  const keys = await memberKeys(tid)
  ck(`the API lists ${MEMBER_KEY} exactly once`, keys.filter((k) => k === MEMBER_KEY).length === 1, keys.join(','))
  await page.screenshot({ path: `${SHOTS}add-members-3-added.png` })

  // A second press is impossible in the UI; the API refuses it too.
  const again = await page.evaluate(
    async ([t, k]) => (await fetch(`/api/threads/${t}/members`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ person_key: k }) })).status,
    [tid, MEMBER_KEY],
  )
  ck('adding them again from the admin’s browser is 409', again === 409, String(again))
  ck('no page errors for the admin', errors.length === 0, errors.join(' | '))
  await browser.close()
}

// ── the member, after: no reload, the sidebar poll brings it in ──
{
  const { page, errors } = member
  await row(page, name).waitFor({ timeout: 15000 }).catch(() => {})
  ck(`${MEMBER_NAME} gets the channel in the sidebar without reloading`, (await row(page, name).count()) === 1)
  await page.screenshot({ path: `${SHOTS}add-members-4-member-sidebar.png` })
  await row(page, name).click()
  await page.waitForTimeout(800)
  ck('the member has no Add members button', (await page.locator('header').getByRole('button', { name: 'Add members' }).count()) === 0)
  await page.locator('header').getByRole('button', { name: `Members of ${name}` }).click()
  await page.waitForTimeout(400)
  ck('their members sheet has no Add someone and says why',
    (await sheet(page).getByRole('button', { name: 'Add someone' }).count()) === 0 &&
      (await sheet(page).getByText('Only an owner or admin can change who is in this channel.').count()) === 1)
  await page.screenshot({ path: `${SHOTS}add-members-5-member-view.png` })
  const status = await page.evaluate(
    async (t) => (await fetch(`/api/threads/${t}/members`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ person_key: 'casey' }) })).status,
    tid,
  )
  ck('the member’s own add from their browser is 403', status === 403, String(status))
  ck('and nobody was added', !(await memberKeys(tid)).includes('casey'))
  ck('no page errors for the member', errors.length === 0, errors.join(' | '))
  await member.browser.close()
}

// ── the create step is unchanged ──
{
  const { browser, page, errors } = await open(ADMIN)
  const fresh = `Birch ${stamp}`
  await page.locator('nav').getByRole('button', { name: 'New channel' }).first().click()
  await page.getByRole('textbox', { name: 'Channel name' }).fill(fresh)
  await page.getByRole('button', { name: 'Create', exact: true }).click()
  await page.waitForTimeout(1200)
  ck('creating a channel still opens the add-people step with Done',
    (await sheet(page).count()) === 1 && (await sheet(page).getByRole('button', { name: 'Done' }).count()) === 1)
  ck('   listing only people not yet in it, nobody marked Added',
    (await pick(page, MEMBER_NAME).count()) === 1 && (await sheet(page).getByText('Added', { exact: true }).count()) === 0)
  await page.screenshot({ path: `${SHOTS}add-members-6-create-step.png` })
  ck('no page errors on the create step', errors.length === 0, errors.join(' | '))
  await browser.close()
}

// ── phone width ──
{
  const { browser, page } = await open(ADMIN, 390)
  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
  const menu = page.getByRole('button', { name: /menu/i }).first()
  if ((await row(page, name).count()) === 0 || !(await row(page, name).isVisible())) await menu.click().catch(() => {})
  await row(page, name).click()
  await page.waitForTimeout(800)
  ck('at phone width the header still offers Add members', await page.locator('header').getByRole('button', { name: 'Add members' }).isVisible())
  await page.screenshot({ path: `${SHOTS}add-members-7-phone-header.png` })
  await browser.close()
}

console.log(`\n${ok.filter(Boolean).length}/${ok.length} passed  (channel ${tid})`)
process.exit(ok.every(Boolean) ? 0 : 1)
