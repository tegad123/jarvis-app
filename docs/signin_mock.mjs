/* Sign a person in for a browser check, the way a person signs in: with Google.
 *
 * There is no PIN. The app's own mock of Google exists only when the app runs
 * with APP_GOOGLE_OAUTH_MOCK=1 (the verify sandbox and the boxed servers do).
 * This walks the same redirects a browser does, picking the Google account at
 * the mock's consent address, and leaves the session cookie in the Playwright
 * context it was given. docs/signin_mock.py is the Python twin.
 *
 *   import { signIn, emailOf } from '../signin_mock.mjs'
 *   await signIn(context, BASE, 'dana')                  // by person key
 *   await signIn(context, BASE, { email: 'x@y.example' })
 *
 * A person key is looked up in the accounts database (VERIFY_HTTP_ACCOUNTS_DB,
 * JARVIS_ACCOUNTS_DB, or the sandbox's), read-only.
 */
import { execFileSync } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const MOCK = '/api/auth/google/mock/authorize'

export function emailOf(who, db) {
  const env = db ? { ...process.env, VERIFY_HTTP_ACCOUNTS_DB: db } : process.env
  return execFileSync('python3', [join(HERE, 'signin_mock.py'), 'email', who], { env, encoding: 'utf8' }).trim()
}

/** `context` is a Playwright BrowserContext (its .request shares the cookies)
 *  or an APIRequestContext. Returns the person key the app now sees, or null. */
export async function signIn(context, base, who, { db } = {}) {
  const email = typeof who === 'string' ? emailOf(who, db) : who.email
  const request = context.request ?? context
  const origin = base.replace(/\/$/, '')
  let url = `${origin}/api/auth/google/start`
  let picked = false
  for (let hop = 0; hop < 8; hop += 1) {
    const r = await request.get(url, { maxRedirects: 0 })
    const to = r.headers()['location']
    if (![301, 302, 303, 307].includes(r.status()) || !to) break
    const next = new URL(to, origin)
    // Whatever origin the app names, the check talks to the one it was given.
    url = origin + next.pathname + next.search
    if (!picked && next.pathname === MOCK) {
      url += `&email=${encodeURIComponent(email)}`
      picked = true
    }
  }
  const session = await request.get(`${origin}/api/session`)
  return session.ok() ? (await session.json()).person_key ?? null : null
}
