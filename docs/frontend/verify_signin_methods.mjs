#!/usr/bin/env node
/**
 * The web sign-in screen draws only the ways in that /api/auth/methods offers.
 *
 * Renders the real screen (frontend/src/jm/SignIn/SignIn.tsx) with
 * react-dom/server after bundling it with esbuild, with the props
 * frontend/src/screens/Login.tsx passes for an answer, and checks:
 *   - the App Review demo tenant's answer
 *     (docs/mobile/fixtures/appreview_auth_methods.json, which
 *     docs/mobile/verify_demo_signin.py requires the stamped tenant to give):
 *     the people and the PIN field, and no Google button, no operator link
 *     and no "Sign in with PIN" link with nothing beside it;
 *   - the same tenant asked on the host: the operator link is there;
 *   - a tenant that offers everything draws everything (presence twin);
 *   - a Google-only tenant draws Google alone, as before;
 *   - Login.tsx hands the server's answer to the screen.
 * --canary renders without the answer, as the screen did before; the demo
 * checks must fail.
 *
 *   node docs/frontend/verify_signin_methods.mjs --node-modules <frontend>/node_modules [--canary]
 */
import { createRequire } from 'node:module'
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const args = process.argv.slice(2)
const nm = resolve(args[args.indexOf('--node-modules') + 1] || 'frontend/node_modules')
const canary = args.includes('--canary')
const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
const require = createRequire(join(nm, 'noop.js'))
const esbuild = require('esbuild')

const demo = JSON.parse(readFileSync(join(repo, 'docs/mobile/fixtures/appreview_auth_methods.json'), 'utf8'))
const answers = {
  demo,
  demoOnHost: { ...demo, passphrase: true },
  everything: { pin: true, passphrase: true, google: true },
  googleOnly: { pin: false, passphrase: false, google: true },
}

const work = mkdtempSync(join(tmpdir(), 'signin-methods-'))
const entry = join(work, 'entry.tsx')
writeFileSync(entry, `
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { SignIn } from ${JSON.stringify(join(repo, 'frontend/src/jm/SignIn/SignIn.tsx'))}
const people = [
  { id: 'owner', name: 'Morgan', title: 'broker (demo)' },
  { id: 'reviewer', name: 'Alex', title: 'agent (App Review login)' },
]
export function run(answers, canary) {
  const out = {}
  for (const [name, m] of Object.entries(answers)) {
    // What Login.tsx passes: google, pin, operatorAccess from the answer.
    const offered = canary ? {} : { google: m.google, pin: m.pin, operatorAccess: m.passphrase }
    out[name] = renderToStaticMarkup(<SignIn people={people} {...offered} />)
  }
  return out
}
`)
const out = join(work, 'bundle.cjs')
await esbuild.build({ entryPoints: [entry], bundle: true, format: 'cjs', platform: 'node', outfile: out,
                      jsx: 'automatic', nodePaths: [nm], logLevel: 'error' })
const r = createRequire(out)(out).run(answers, canary)
rmSync(work, { recursive: true, force: true })

const has = (html) => ({
  google: html.includes('Continue with Google'),
  pinLink: html.includes('Sign in with PIN') || html.includes('Hide PIN sign-in'),
  operator: html.includes('Operator access'),
  pinField: /<input[^>]*placeholder="PIN"/.test(html),
  people: html.includes('Alex') && html.includes('Morgan'),
  passphraseField: /<input[^>]*placeholder="Operator passphrase"/.test(html),
  buttons: (html.match(/<button/g) || []).length,
})
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)

let pass = 0, total = 0
const check = (label, ok, got) => {
  total++; if (ok) pass++
  console.log(`  ${ok ? 'PASS' : 'FAIL'}  ${label}${ok ? '' : `  ${JSON.stringify(got)}`}`)
}
console.log(canary ? 'CANARY: the screen is not told what is offered' : 'real screen')

const d = has(r.demo)
check(`the demo tenant's answer is the PIN alone (${JSON.stringify(demo)})`,
      same(demo, { pin: true, passphrase: false, google: false, apple: false }), demo)
check('demo tenant: no "Continue with Google"', !d.google, d)
check('   no "Operator access", and no passphrase field', !d.operator && !d.passphraseField, d)
check('   the people to choose from and the PIN field are open, with no "Sign in with PIN" link to find first',
      d.people && d.pinField && !d.pinLink, d)
check('   the only buttons are the two people, show-PIN and Continue', d.buttons === 4, d)
const h = has(r.demoOnHost)
check('the demo tenant asked on the host: the PIN form, the operator link, still no Google',
      h.pinField && h.operator && !h.google && !h.pinLink, h)
const e = has(r.everything)
check('a tenant that offers everything: Google, the PIN link and the operator link are all drawn',
      e.google && e.pinLink && e.operator && !e.pinField, e)
const g = has(r.googleOnly)
check('a Google-only tenant: Google alone', g.google && !g.pinLink && !g.operator && !g.pinField && g.buttons === 1, g)

const login = readFileSync(join(repo, 'frontend/src/screens/Login.tsx'), 'utf8').replace(/\s+/g, '')
check('Login.tsx hands the server\'s answer to the screen (google, pin, operatorAccess from /api/auth/methods)',
      login.includes('google={methods.google}pin={methods.pin}operatorAccess={methods.passphrase}')
      && login.includes('getAuthMethods(),getPeople()]).then(([offered,roster])=>{setMethods(offered)'), null)
const settings = readFileSync(join(repo, 'frontend/src/screens/Settings.tsx'), 'utf8').replace(/\s+/g, '')
check('Settings offers Connect only where Google is offered',
      settings.includes("constshowConnect=!connected&&phase!=='disconnecting'&&googleOffered")
      && settings.includes('setGoogleOffered((awaitgetAuthMethods()).google)'), null)
console.log(`\n${pass}/${total} passed`)
process.exit(pass === total ? 0 : 1)
