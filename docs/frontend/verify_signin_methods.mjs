#!/usr/bin/env node
/**
 * The web sign-in screen draws only the ways in that /api/auth/methods offers,
 * and never a PIN.
 *
 * Renders the real screen (frontend/src/jm/SignIn/SignIn.tsx) with
 * react-dom/server after bundling it with esbuild, with the props
 * frontend/src/screens/Login.tsx passes for an answer, and checks:
 *   - the App Review demo tenant's answer
 *     (docs/mobile/fixtures/appreview_auth_methods.json, which
 *     docs/mobile/verify_demo_signin.py requires the stamped tenant to give):
 *     the Google button and nothing else, no operator link;
 *   - the same tenant asked on the host: the operator link is there too;
 *   - a tenant with Apple and no Google: one sentence saying where to sign
 *     in, and no button; a tenant with neither: one sentence, no button;
 *   - operator access alone: the link and its form, no Google button;
 *   - an answer from an older server that still says pin: true draws no PIN;
 *   - no render says "PIN" anywhere, and the matcher that says so can fire;
 *   - Login.tsx hands the server's answer to the screen, and the web no
 *     longer asks for the roster or sends a PIN.
 * --canary renders without the answer; the checks on what is NOT drawn must
 * fail.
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
  appleOnly: { pin: false, passphrase: false, google: false, apple: true },
  nothing: { pin: false, passphrase: false, google: false, apple: false },
  operatorOnly: { pin: false, passphrase: true, google: false, apple: false },
  olderServer: { pin: true, passphrase: true, google: true },
}

const work = mkdtempSync(join(tmpdir(), 'signin-methods-'))
const entry = join(work, 'entry.tsx')
writeFileSync(entry, `
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { SignIn } from ${JSON.stringify(join(repo, 'frontend/src/jm/SignIn/SignIn.tsx'))}
export function run(answers, canary) {
  const out = {}
  for (const [name, m] of Object.entries(answers)) {
    // What Login.tsx passes: google, apple, operatorAccess from the answer.
    const offered = canary ? {} : { google: m.google, apple: m.apple, operatorAccess: m.passphrase }
    out[name] = renderToStaticMarkup(<SignIn {...offered} />)
    out[name + ':operator'] = renderToStaticMarkup(<SignIn {...offered} defaultMode="operator" />)
  }
  return out
}
`)
const out = join(work, 'bundle.cjs')
await esbuild.build({ entryPoints: [entry], bundle: true, format: 'cjs', platform: 'node', outfile: out,
                      jsx: 'automatic', nodePaths: [nm], logLevel: 'error' })
const r = createRequire(out)(out).run(answers, canary)
rmSync(work, { recursive: true, force: true })

const saysPin = (html) => /\bPIN\b/.test(html) || /placeholder="PIN"/i.test(html)
const has = (html) => ({
  google: html.includes('Continue with Google'),
  pin: saysPin(html),
  operator: html.includes('Operator access'),
  passphraseField: /<input[^>]*placeholder="Operator passphrase"/.test(html),
  inputs: (html.match(/<input/g) || []).length,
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
check(`the demo tenant's answer is Google and Apple, no PIN and no passphrase (${JSON.stringify(demo)})`,
      same(demo, { pin: false, passphrase: false, google: true, apple: true }), demo)
check('demo tenant: "Continue with Google" is the one button', d.google && d.buttons === 1 && d.inputs === 0, d)
check('   no "Operator access", and no passphrase field', !d.operator && !d.passphraseField, d)
check('   asked for the operator form anyway, it still draws only Google',
      same(has(r['demo:operator']), d), has(r['demo:operator']))
const h = has(r.demoOnHost)
check('the demo tenant asked on the host: Google and the operator link', h.google && h.operator && h.buttons === 2, h)
const ho = has(r['demoOnHost:operator'])
check('   the operator form is the passphrase field alone, with a way back and no Google button',
      ho.passphraseField && ho.inputs === 1 && !ho.google && r['demoOnHost:operator'].includes('Back to sign in'), ho)
const a = has(r.appleOnly)
check('Apple and no Google: no button, and one sentence saying where to sign in',
      a.buttons === 0 && a.inputs === 0 && r.appleOnly.includes('This team signs in with Apple, in the Jarvis iPhone app.'), a)
const n = has(r.nothing)
check('neither: no button, and "Nobody can sign in at this address."',
      n.buttons === 0 && n.inputs === 0 && r.nothing.includes('Nobody can sign in at this address.'), n)
const o = has(r.operatorOnly)
check('operator access alone: its link, no Google button', !o.google && o.operator && o.buttons === 1, o)
const old = has(r.olderServer)
check('an older server\'s "pin": true draws no PIN: Google and the operator link, as for any tenant with both',
      old.google && old.operator && !old.pin && old.inputs === 0 && old.buttons === 2, old)
const withPin = Object.entries(r).filter(([, html]) => saysPin(html)).map(([name]) => name)
check(`none of the ${Object.keys(r).length} renders says PIN`, withPin.length === 0 && Object.keys(r).length === 12, withPin)
check('   and the matcher can fire: it finds a PIN link and a PIN field, and not "pinned" or "spinner"',
      saysPin('<button>Sign in with PIN</button>') && saysPin('<input placeholder="PIN">')
      && !saysPin('<p>pinned by the spinner</p>'), null)

const squash = (path) => readFileSync(join(repo, path), 'utf8').replace(/\s+/g, '')
const login = squash('frontend/src/screens/Login.tsx')
check('Login.tsx hands the server\'s answer to the screen (google, apple, operatorAccess from /api/auth/methods)',
      login.includes('google={methods.google}apple={methods.apple}operatorAccess={methods.passphrase}')
      && login.includes('getAuthMethods().then(setMethods)'), null)
const api = squash('frontend/src/lib/api.ts')
check('the web sends the operator passphrase and nothing else to /api/login, and never asks for /api/people',
      api.includes("JSON.stringify({passphrase})") && !api.includes('/api/people') && !/\bpin\b/i.test(api), null)
const settings = squash('frontend/src/screens/Settings.tsx')
check('Settings offers Connect only where Google is offered',
      settings.includes("constshowConnect=!connected&&phase!=='disconnecting'&&googleOffered")
      && settings.includes('setGoogleOffered((awaitgetAuthMethods()).google)'), null)
console.log(`\n${pass}/${total} passed`)
process.exit(pass === total ? 0 : 1)
