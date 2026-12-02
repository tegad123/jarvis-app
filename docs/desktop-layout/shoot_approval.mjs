import { chromium } from 'playwright'; import { signIn } from '../signin_mock.mjs'
const BASE=process.argv[2], OUT=new URL('./shots/', import.meta.url).pathname
const b=await chromium.launch(); const p=await b.newPage({viewport:{width:1440,height:900}})
const seen=await signIn(p.context(),BASE,'dana'); if(seen!=='dana') throw new Error(`sign-in dana: the app sees ${seen}`)
await p.goto(BASE,{waitUntil:'networkidle'})
await p.waitForSelector('ol > li'); await p.getByRole('button',{name:/^Approvals$/}).click(); await p.waitForTimeout(1000)
const card = p.locator('article, li', {hasText:'William Mchenry'}).first(); await card.scrollIntoViewIfNeeded()
const txt = await card.innerText(); console.log(JSON.stringify({hasBody: /second walk-/.test(txt), hasPreviewKey: /preview/i.test(txt), snippet: txt.replace(/\n/g,' | ').slice(0,300)}))
await p.screenshot({path:`${OUT}after-1440-approval-fullbody.png`}); await b.close()
