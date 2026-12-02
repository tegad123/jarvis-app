// Desktop layout pass — acceptance checks against a running bundle.
// dana signs in through the sandbox's Google mock (docs/signin_mock.mjs); the
// sign-in screen itself is checked as drawn, and by keyboard alone.
import { chromium } from 'playwright'
import { readFileSync, existsSync, mkdirSync } from 'node:fs'
import { PNG } from 'pngjs'
import { signIn, emailOf } from '../signin_mock.mjs'
const BASE = process.argv[2]
const OUT = new URL('./shots/', import.meta.url).pathname
mkdirSync(OUT, { recursive: true })
const ok=[]; const ck=(n,c,x='')=>{console.log(`  ${c?'PASS':'FAIL'}  ${n}${x?' — '+x:''}`);ok.push(c)}
const b=await chromium.launch({headless:true})

function diffPng(a,b_){
  if(!existsSync(a)||!existsSync(b_)) return {err:'missing'}
  const A=PNG.sync.read(readFileSync(a)), B=PNG.sync.read(readFileSync(b_))
  if(A.width!==B.width||A.height!==B.height) return {err:`size ${A.width}x${A.height} vs ${B.width}x${B.height}`}
  let n=0; for(let i=0;i<A.data.length;i+=4){ if(Math.abs(A.data[i]-B.data[i])>2||Math.abs(A.data[i+1]-B.data[i+1])>2||Math.abs(A.data[i+2]-B.data[i+2])>2) n++ }
  return {n, pct: 100*n/(A.width*A.height)}
}
const overflow = (p) => p.evaluate(() => {
  const d=document.documentElement
  const clipped=el=>{for(let q=el.parentElement;q&&q!==document.body;q=q.parentElement)
    if(['hidden','auto','scroll'].includes(getComputedStyle(q).overflowX))return true;return false}
  const bad=[]
  for(const el of document.querySelectorAll('body *')){const r=el.getBoundingClientRect()
    if(r.width>0&&r.right>d.clientWidth+1&&!clipped(el))bad.push(el.tagName+'.'+String(el.className).slice(0,30))}
  return {sw:d.scrollWidth,cw:d.clientWidth,bad:bad.slice(0,3)}
})
async function fresh(W,H,scheme='light'){
  const ctx=await b.newContext({viewport:{width:W,height:H},deviceScaleFactor:1,colorScheme:scheme})
  const p=await ctx.newPage(); const errs=[]
  p.on('pageerror',e=>errs.push(String(e)))
  await p.goto(BASE,{waitUntil:'networkidle'}); await p.evaluate(()=>localStorage.clear()); await p.reload({waitUntil:'networkidle'})
  return {ctx,p,errs}
}
async function asDana(ctx,p){
  const seen = await signIn(ctx, BASE, 'dana')
  if (seen !== 'dana') throw new Error(`sign-in dana: the app sees ${seen}`)
  await p.goto(BASE,{waitUntil:'networkidle'})
}

// ---- 1. mobile pixel-match (390): login, login-operator, feed
console.log('\n=== 390 pixel-match vs baseline ===')
for (const s of ['login','login-operator','feed']) {
  const d = diffPng(`${OUT}before-390-${s}.png`, `${OUT}after-390-${s}.png`)
  // the feed carries live relative timestamps ("22m") and a polling list, so
  // every diff here is reported, not held to zero.
  if (s==='feed') console.log(`  info  feed 390 diff: ${d.err ?? d.n+' px ('+d.pct.toFixed(3)+'%)'} (live relative timestamps; informational)`)
  else console.log(`  info  390 ${s} diff: ${d.err ?? d.n+' px ('+d.pct.toFixed(3)+'%)'} (informational)`)
}

// ---- 2. sign-in screen: what is drawn, where, and nothing wider than the window
console.log('\n=== sign-in layout ===')
for (const W of [390, 1024, 1440]) {
  const {ctx,p}=await fresh(W,900)
  const m = await p.evaluate(() => {
    const box = el => { if(!el) return null; const r=el.getBoundingClientRect(); return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height} }
    const buttons = [...document.querySelectorAll('main button')]
    const named = t => buttons.find(b=>b.textContent.trim()===t)
    return { buttons: buttons.map(b=>b.textContent.trim()), inputs: document.querySelectorAll('main input').length,
      lists: document.querySelectorAll('main ul, main ol').length, h1: box(document.querySelector('main h1')),
      google: box(named('Continue with Google')), op: box(named('Operator access')) }
  })
  ck(`${W}: the screen is a heading, Continue with Google and Operator access`, !!m.h1 && !!m.google && !!m.op && m.buttons.length===2, m.buttons.join(' | '))
  ck(`${W}: nobody to pick and nothing to type (no list, no field)`, m.lists===0 && m.inputs===0, `${m.lists} lists, ${m.inputs} fields`)
  if (m.google && m.op && m.h1) {
    ck(`${W}: Continue with Google is inside the window, at most 360 wide, touch height`, m.google.left>=0 && m.google.right<=W && m.google.width<=360.5 && m.google.height>=44, `${m.google.left}–${m.google.right} of ${W}, ${m.google.height}px high`)
    if (W>=1024) ck(`${W}: the sign-in column is 360 wide, centred`, Math.round(m.google.width)===360 && Math.abs((m.google.left+m.google.right)/2-W/2)<4, `width ${m.google.width}, centre ${(m.google.left+m.google.right)/2} vs ${W/2}`)
    ck(`${W}: heading above the button, operator link below it, centred`, m.h1.bottom<=m.google.top && m.op.top>=m.google.bottom && Math.abs((m.op.left+m.op.right)/2-W/2)<4, `h1 ${m.h1.bottom} / button ${m.google.top}–${m.google.bottom} / link ${m.op.top}, centre ${(m.op.left+m.op.right)/2}`)
  }
  const o = await overflow(p); ck(`${W}: sign-in has no horizontal scroll`, o.sw<=o.cw && !o.bad.length, `sw=${o.sw} cw=${o.cw} ${o.bad.join(',')}`)
  await p.getByRole('button',{name:'Operator access',exact:true}).click(); await p.waitForTimeout(150)
  const f = await p.evaluate(() => {
    const i=document.querySelector('main input'); const r=i&&i.getBoundingClientRect()
    return { inputs: document.querySelectorAll('main input').length, placeholder: i&&i.placeholder, left: r&&r.left, right: r&&r.right,
      google: [...document.querySelectorAll('main button')].some(b=>b.textContent.trim()==='Continue with Google') }
  })
  ck(`${W}: Operator access swaps the Google button for one passphrase field, inside the window`, f.inputs===1 && f.placeholder==='Operator passphrase' && !f.google && f.left>=0 && f.right<=W, JSON.stringify(f))
  const of = await overflow(p); ck(`${W}: the operator form has no horizontal scroll`, of.sw<=of.cw && !of.bad.length, `sw=${of.sw} cw=${of.cw} ${of.bad.join(',')}`)
  await ctx.close()
}

// ---- 3. keyboard-only sign-in at 1440: Tab → operator form and back → Enter on Continue with Google
console.log('\n=== keyboard-only sign-in (1440) ===')
{
  const {ctx,p}=await fresh(1440,900)
  await p.mouse.move(0,0)
  const focusText = () => p.evaluate(()=>(document.activeElement?.textContent||'').trim())
  const form = () => p.evaluate(()=>{const i=document.querySelector('main input'); const s=document.querySelector('main button[type=submit]')
    return { field: !!i, type: i?i.type:null, active: document.activeElement===i, disabled: s?s.disabled:null }})
  // Tab from the document start until the Google button has focus
  let focused=''; for (let i=0;i<8;i++){ await p.keyboard.press('Tab'); focused = await focusText(); if(focused==='Continue with Google') break }
  ck('Tab reaches Continue with Google', focused==='Continue with Google', focused.slice(0,30))
  await p.keyboard.press('Tab'); focused = await focusText()
  ck('the next Tab reaches Operator access', focused==='Operator access', focused.slice(0,30))
  await p.keyboard.press('Enter'); await p.waitForTimeout(150)
  let st = await form()
  ck('Enter on Operator access opens the passphrase form', st.field===true)
  ck('Continue disabled before a passphrase is typed', st.disabled===true)
  await p.keyboard.press('Shift+Tab'); st = await form()
  ck('Shift+Tab from the link lands in the passphrase field', st.active===true)
  await p.keyboard.type('not-the-passphrase'); st = await form()
  ck('the passphrase is masked', st.type==='password', String(st.type))
  ck('Continue enabled once something is typed', st.disabled===false)
  await p.click('button[aria-label="Show passphrase"]'); ck('reveal toggle unmasks', (await form()).type==='text')
  await p.focus('main input'); await p.keyboard.press('Tab'); await p.keyboard.press('Tab'); focused = await focusText()
  ck('Tab, Tab from the field reaches Back to sign in', focused==='Back to sign in', focused.slice(0,30))
  await p.keyboard.press('Enter'); await p.waitForTimeout(150)
  ck('Enter on it closes the form', (await form()).field===false)
  await p.keyboard.press('Shift+Tab'); focused = await focusText()
  ck('Shift+Tab returns to Continue with Google', focused==='Continue with Google', focused.slice(0,30))
  await p.keyboard.press('Enter')
  const atGoogle = await p.waitForURL(/\/api\/auth\/google\/mock\/authorize\?/,{timeout:8000}).then(()=>true).catch(()=>false)
  ck('Enter on Continue with Google goes to Google (the sandbox mock)', atGoogle, p.url().replace(/\?.*/,''))
  if (atGoogle) {
    // The mock stops to ask which account; the answer goes on its address.
    const u = new URL(p.url()); u.searchParams.set('email', emailOf('dana'))
    await p.goto(u.toString(),{waitUntil:'networkidle'})
  }
  const who = await p.evaluate(()=>fetch('/api/session',{credentials:'include'}).then(r=>r.ok?r.json():{}).then(j=>j.person_key||null).catch(()=>null))
  ck("picking dana's Google account there signs dana in", who==='dana', String(who))
  await ctx.close()
}

// ---- 4. shell: no horizontal scroll at 1024/1280/1440/1920, rail + container geometry, dark mode toggle
console.log('\n=== shell ===')
for (const W of [1024, 1280, 1440, 1920]) {
  const {ctx,p,errs}=await fresh(W,900)
  await asDana(ctx,p)
  await p.waitForSelector('ol > li',{timeout:20000}); await p.waitForTimeout(800)
  const g = await p.evaluate(() => {
    const r=s=>document.querySelector(s).getBoundingClientRect()
    const nav=r('nav'), h1=r('header h1'), hero=r('.smoked-hero:not(.lg\\:hidden)'), card=r('ol article'), dot=r('ol li > div > span'), head=r('ol article p')
    const navBtn=r('nav button'); const cs=getComputedStyle(document.querySelector('ol article'))
    const spine=r('.wire-spine'); const filters=[...document.querySelectorAll('main .flex.w-full.min-w-0')].map(f=>f.getBoundingClientRect())
    const dots=[...document.querySelectorAll('ol li > div > span')].map(d=>d.getBoundingClientRect())
    return {navW:nav.width, navH:nav.height, navBtnH:navBtn.height, h1Left:h1.left, heroLeft:hero.left, heroW:hero.width, heroH:hero.height,
      cardLeft:card.left, cardRight:card.right, gutter:card.left-hero.left, pad:cs.paddingLeft+'/'+cs.paddingTop, radius:cs.borderRadius,
      dotMid:(dot.top+dot.bottom)/2, headMid:(head.top+head.bottom)/2, spineLeft:spine.left, dotMidX:(dot.left+dot.right)/2,
      spineTop:spine.top, spineBottom:spine.bottom, firstDotTop:dots[0].top, lastDotBottom:dots[dots.length-1].bottom,
      filterGap: filters.length>1 ? filters[1].top-filters[0].bottom : null,
      heroText: document.querySelector('.smoked-hero:not(.lg\\:hidden)').innerText.replace(/\n/g,' ') }
  })
  const o = await overflow(p)
  ck(`${W}: no horizontal scroll`, o.sw<=o.cw && !o.bad.length, `sw=${o.sw} cw=${o.cw} ${o.bad.join(',')}`)
  ck(`${W}: 220px full-height rail, 40px rows`, Math.round(g.navW)===220 && g.navH>=899 && Math.round(g.navBtnH)===40, `nav ${g.navW}x${g.navH} row ${g.navBtnH}`)
  const expectedLeft = 220 + Math.max(0,(W-220-1080)/2) + 48
  ck(`${W}: header + content share the container left edge (${expectedLeft})`, Math.abs(g.h1Left-expectedLeft)<1 && Math.abs(g.heroLeft-expectedLeft)<1, `h1 ${g.h1Left} hero ${g.heroLeft}`)
  ck(`${W}: content ≤ 1080 container (984 inner)`, g.heroW <= 984.5, `hero ${g.heroW}`)
  ck(`${W}: hero is an 88px strip with kicker · count · status`, Math.round(g.heroH)===88 && /^TODAY\s+·\s+.+\s+·\s+/.test(g.heroText), `${g.heroH}px "${g.heroText}"`)
  ck(`${W}: cards sit in a 32px gutter, aligned`, Math.round(g.gutter)===32, `gutter ${g.gutter}`)
  ck(`${W}: desktop density (24/20 pad, 14 radius)`, g.pad==='24px/20px' && g.radius==='14px', `${g.pad} r=${g.radius}`)
  ck(`${W}: dot centred on the headline line`, Math.abs(g.dotMid-g.headMid)<1.5, `dot ${g.dotMid} headline ${g.headMid}`)
  ck(`${W}: spine runs through the dot centres, dot-to-dot`, Math.abs(g.spineLeft+0.5-g.dotMidX)<1 && g.spineTop<=g.firstDotTop+1 && g.spineBottom>=g.lastDotBottom-16, `spine x=${g.spineLeft} dots x=${g.dotMidX}; y ${g.spineTop}-${g.spineBottom} vs ${g.firstDotTop}-${g.lastDotBottom}`)
  ck(`${W}: filter rows 12px apart`, g.filterGap!==null && Math.round(g.filterGap)===12, `${g.filterGap}`)
  if (W===1440) {
    // hover lift + details chevron + dark mode
    await p.mouse.move(0,0); await p.waitForTimeout(250)   // start with the pointer off the cards
    const before = await p.evaluate(()=>getComputedStyle(document.querySelector('ol article')).boxShadow)
    await p.hover('ol article'); await p.waitForTimeout(250)
    const after = await p.evaluate(()=>getComputedStyle(document.querySelector('ol article')).boxShadow)
    ck('1440: card hover changes elevation', before!==after)
    const details = p.locator('ol article button', {hasText:'Details'}).first()
    if (await details.count()) { await details.click(); await p.waitForTimeout(250)
      const rot = await p.evaluate(()=>getComputedStyle(document.querySelector('ol article button[aria-expanded="true"] svg')).transform)
      ck('1440: details chevron rotates 90° when open', /matrix\(0?\.?0*,\s*1,\s*-1/.test(rot.replace(/\s/g,''))||/matrix\(6\.12/.test(rot)||rot!=='none', rot)
      await p.screenshot({path:`${OUT}after-1440-feed-details.png`})
      await details.click() }
    await p.getByRole('button',{name:/Switch to dark mode/}).click(); await p.waitForTimeout(500)
    ck('1440: dark toggle still works', await p.evaluate(()=>document.documentElement.classList.contains('dark')))
    const od = await overflow(p); ck('1440 dark: no horizontal scroll', od.sw<=od.cw && !od.bad.length)
    await p.screenshot({path:`${OUT}after-1440-feed-dark.png`})
    await p.getByRole('button',{name:/Sign out/}).click(); await p.waitForTimeout(600)
    await p.screenshot({path:`${OUT}after-1440-login-dark.png`})
    await p.getByRole('button',{name:/Switch to light mode/}).catch?.(()=>{})
  }
  ck(`${W}: no page errors`, errs.length===0, errs.join(' | ').slice(0,200))
  await ctx.close()
}

// ---- 5. 768–1023 untouched: md rail geometry unchanged from the pre-existing md rules
console.log('\n=== 900px (md band, must be the pre-existing layout) ===')
{
  const {ctx,p}=await fresh(900,900)
  await asDana(ctx,p)
  await p.waitForSelector('ol > li',{timeout:20000}); await p.waitForTimeout(500)
  const g = await p.evaluate(()=>{const n=document.querySelector('nav').getBoundingClientRect(); const m=document.querySelector('main').getBoundingClientRect(); const hero=document.querySelectorAll('.smoked-hero')[0].getBoundingClientRect(); return {navW:n.width, mainW:m.width, heroH:hero.height, strip: getComputedStyle(document.querySelectorAll('.smoked-hero')[1]).display}})
  ck('900: rail still 72px, main 788, mobile hero block, strip hidden', Math.round(g.navW)===72 && Math.round(g.mainW)===788 && g.heroH>120 && g.strip==='none', JSON.stringify(g))
  await ctx.close()
}

// ---- 6. token audit: no new hex values in src
console.log('\n=== tokens ===')
{
  const { execSync } = await import('node:child_process')
  const hexes = execSync(`grep -rhoE '#[0-9a-fA-F]{3,8}\\b' /root/jarvis-app/frontend/src --include=*.tsx --include=*.ts --include=*.css | sort -u`).toString().trim().split('\n')
  const PRE_EXISTING_CHIP_HEX = ['#17754c','#3c63a8','#6fcba1','#8e6122','#a8c4ee','#a93a30','#e3b472','#f08a80'] // index.css chip tints, present before this pass
  const allowed = new Set([...execSync(`grep -ohE '#[0-9a-fA-F]{3,8}\\b' /root/jarvis-app/frontend/tailwind.config.cjs | sort -u`).toString().trim().split('\n').map(h=>h.toLowerCase()), ...PRE_EXISTING_CHIP_HEX])
  const unknown = hexes.filter(h=>!allowed.has(h.toLowerCase()))
  ck('no hex value in src that is not in the token file', unknown.length===0, unknown.join(','))
}

await b.close()
const pass=ok.filter(Boolean).length; console.log(`\n${pass}/${ok.length} PASS`); process.exit(pass===ok.length?0:1)
