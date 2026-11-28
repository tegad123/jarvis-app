// Usage: NODE_PATH=... node shoot.mjs <base> <tag>
// Shoots the sign-in screen, its operator form and the feed at 390 and 1440 (light).
// dana signs in through the sandbox's Google mock (docs/signin_mock.mjs).
import { chromium } from 'playwright'
import { mkdirSync } from 'node:fs'
import { signIn } from '../signin_mock.mjs'
const BASE = process.argv[2], TAG = process.argv[3] || 'now'
const OUT = new URL('./shots/', import.meta.url).pathname
mkdirSync(OUT, { recursive: true })
const b = await chromium.launch({ headless: true })
for (const [W,H] of [[390,844],[1440,900]]) {
  const ctx = await b.newContext({ viewport:{width:W,height:H}, deviceScaleFactor:1, colorScheme:'light' })
  const p = await ctx.newPage()
  await p.goto(BASE, { waitUntil:'networkidle' })
  await p.evaluate(()=>{localStorage.clear()})
  await p.reload({ waitUntil:'networkidle' }); await p.waitForTimeout(400)
  await p.screenshot({ path: `${OUT}${TAG}-${W}-login.png`, fullPage: W<1000 })
  await p.getByRole('button',{name:'Operator access',exact:true}).click(); await p.waitForTimeout(200)
  await p.screenshot({ path: `${OUT}${TAG}-${W}-login-operator.png`, fullPage: W<1000 })
  const seen = await signIn(ctx, BASE, 'dana')
  if (seen !== 'dana') throw new Error(`sign-in dana: the app sees ${seen}`)
  await p.goto(BASE, { waitUntil:'networkidle' })
  await p.waitForSelector('ol > li',{timeout:20000}); await p.waitForTimeout(1200)
  await p.screenshot({ path: `${OUT}${TAG}-${W}-feed.png` })
  await ctx.close()
}
await b.close(); console.log('shot', TAG)
