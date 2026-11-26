// 墙面铺装设计与按位交付 —— 真实浏览器全流程验证
// 运行：先启动后端（./scripts/dev_backend.sh），再
//   LD_LIBRARY_PATH=/tmp/chromelibs/root/usr/lib/x86_64-linux-gnu node wallflow.mjs
// （本容器无 root，chromium 系统库解包在 /tmp/chromelibs/root；有根环境可省略）
import { chromium } from 'playwright'

const B = process.env.APP_BASE || 'http://127.0.0.1:8000'
const OUT = process.env.OUT_DIR || 'ui-shots-wall'
const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] })
const ctx = await browser.newContext({ viewport: { width: 1560, height: 1000 } })
const page = await ctx.newPage()
const errs = []
page.on('pageerror', (e) => errs.push('PAGEERROR ' + e.message))
page.on('response', (r) => { if (r.request().method() !== 'GET' && !r.url().includes('login')) console.log('  RESP', r.status(), r.url().replace(B, '')) })
page.on('console', (m) => {
  // 409 等预期内的业务拒绝也会被浏览器记为 resource 错误，不属于前端故障
  if (m.type() === 'error' && !m.text().includes('Failed to load resource')) errs.push('CONSOLE ' + m.text())
})

const { mkdirSync } = await import('node:fs')
mkdirSync(OUT, { recursive: true })
const shot = async (n, full = true) => page.screenshot({ path: `${OUT}/${n}.png`, fullPage: full })
const step = (msg) => console.log('== ' + msg)

async function login(user, pass) {
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.evaluate(() => localStorage.clear())
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.fill('input[type=text]', user)
  await page.fill('input[type=password]', pass)
  await page.click('button[type=submit]')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(400)
}

async function apiAs(user, pass, method, path, body) {
  const res = await page.request.post(B + '/api/auth/login', { data: { username: user, password: pass } })
  const { token } = await res.json()
  const r = await page.request.fetch(B + '/api' + path, {
    method,
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    data: body,
  })
  return r
}

async function wallDetail(user = 'installer', pass = 'installer123') {
  return (await apiAs(user, pass, 'GET', '/walls/1')).json()
}

async function cutAllPending() {
  await login('cutter', 'cutter123')
  await page.goto(B + '/walls/1/install', { waitUntil: 'networkidle' })
  await page.waitForTimeout(700)
  for (let i = 0; i < 8; i++) {
    const btn = page.locator('button:has-text("裁切完成")').first()
    if ((await btn.count()) === 0) break
    await btn.click()
    await page.waitForTimeout(600)
  }
}

async function issueCodes(codes) {
  await login('picker', 'picker123')
  await page.goto(B + '/walls/1/install', { waitUntil: 'networkidle' })
  await page.waitForTimeout(700)
  for (const code of codes) {
    await page.fill('input.scan-input', code)
    await page.click('button:has-text("出件")')
    await page.waitForTimeout(500)
  }
}

async function installCodes(codes) {
  await login('site', 'site123')
  await page.goto(B + '/walls/1/install', { waitUntil: 'networkidle' })
  await page.waitForTimeout(700)
  for (const code of codes) {
    await page.fill('input.scan-input', code)
    await page.click('button:has-text("签收")')
    await page.waitForTimeout(500)
  }
}

// ---------------------------------------------------------------- 1. 两种排版比较
step('1. designer：两种板列布局比较（5次修宽 vs 2次修宽）')
await login('designer', 'designer123')
await page.goto(B + '/walls', { waitUntil: 'networkidle' })
await page.waitForTimeout(500)
await shot('w01-walls')
await page.click('button:has-text("打开")')
await page.waitForLoadState('networkidle')
await page.waitForTimeout(600)
await page.click('tr:has-text("整板居中")')
await page.waitForTimeout(400)
await shot('w02-design-compare')

// ---------------------------------------------------------------- 2. 拖动孔边重算
step('2. designer：拖动洞口右边缘，面积/裁件图按实际几何重算')
await page.evaluate(() => window.scrollTo(0, 0)) // 表格点击后页面下滚，先回到画布
await page.locator('svg.wall-svg').scrollIntoViewIfNeeded()
await page.waitForTimeout(300)
const handle = page.locator('svg.wall-svg rect.handle').nth(1) // O1 右边手柄
const hb = await handle.boundingBox()
await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2)
await page.mouse.down()
await page.mouse.move(hb.x + hb.width / 2 + 60, hb.y + hb.height / 2, { steps: 6 })
await page.mouse.up()
await page.waitForTimeout(900)
const banner = await page.locator('.alert.info').first().textContent()
console.log('   重算横幅:', banner.replace(/\s+/g, ' ').slice(0, 130))
await shot('w03-drag-recompute')

// ---------------------------------------------------------------- 3. 插座禁缝区使旧排版失效
step('3. designer：横向 2000mm 加入宽 100mm 插座禁缝区')
await page.fill('input[placeholder="横向位置"]', '2000')
await page.fill('input[placeholder="宽度"]', '100')
await page.click('button:has-text("＋ 加禁缝区")')
await page.waitForTimeout(900)
await page.click('tr:has-text("均匀分缝")')
await page.waitForTimeout(400)
console.log('   均匀方案违规卡片:', (await page.locator('.card:has-text("违规项")').count()) > 0 ? '已出现' : '未出现!')
await shot('w04-socket-invalidates')

// ---------------------------------------------------------------- 4. 旧标签页提交被拒 + 批准
step('4. installer：旧标签页提交 409 → 自动刷新 → 当前版本批准')
await login('installer', 'installer123')
await page.goto(B + '/walls/1/approve', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
const v0 = (await wallDetail()).version
console.log('   批准页基于版本: v' + v0)
// 他处（设计员）修改墙面 → 版本前进，模拟另一标签页已改图
await apiAs('designer', 'designer123', 'PATCH', '/walls/1', { base_version: v0, name: '样板间西墙（已复核）' })
await page.locator('tr:has-text("整板居中") button:has-text("批准此排版")').click()
await page.waitForTimeout(1000)
const staleToast = await page.locator('.toast').last().textContent().catch(() => '')
console.log('   旧版本提交 toast:', staleToast.slice(0, 90))
await shot('w05-stale-tab-rejected')
await page.waitForTimeout(600)
await page.locator('tr:has-text("整板居中") button:has-text("批准此排版")').click()
await page.waitForTimeout(1200)
const okBanner = await page.locator('.alert.good').textContent()
console.log('   批准成功:', okBanner.replace(/\s+/g, ' ').slice(0, 130))
await shot('w06-approved')

// ---------------------------------------------------------------- 5. 裁切 + 部分出件
step('5. cutter 裁切全部 5 块；picker 出件前 2 块')
await cutAllPending()
let d = await wallDetail('picker', 'picker123')
const firstTwo = d.panels.slice(0, 2).map((p) => p.code)
await issueCodes(firstTwo)
await shot('w07-cut-issue')

// ---------------------------------------------------------------- 6. 墙面修订：重匹配与余件
step('6. 修订：设计员移动洞口 → 批准预演（重匹配/余件）→ 重批准')
await apiAs('designer', 'designer123', 'PATCH', '/walls/1/openings/O1', { x: 3400, w: 800 })
await login('installer', 'installer123')
await page.goto(B + '/walls/1/approve', { waitUntil: 'networkidle' })
await page.waitForTimeout(800)
const previewText = await page.locator('tr:has-text("整板居中")').textContent()
console.log('   批准预演:', previewText.replace(/\s+/g, ' ').slice(0, 150))
await shot('w08-revision-preview')
await page.locator('tr:has-text("整板居中") button:has-text("批准此排版")').click()
await page.waitForTimeout(1200)
const surplusCount = (await wallDetail()).surplus_panels.length
console.log('   余件数量:', surplusCount)
await shot('w09-rematch-surplus')

// ---------------------------------------------------------------- 7. 新位置加工出件
step('7. 新位置裁切、出件')
await cutAllPending()
d = await wallDetail('picker', 'picker123')
const toIssue = d.panels.filter((p) => p.status === 'cut').map((p) => p.code)
console.log('   待出件:', toIssue.length)
await issueCodes(toIssue)

// ---------------------------------------------------------------- 8. 按位签收（留一块演示缺件）
step('8. site：按位扫码签收 4/5，同位置重复扫码幂等')
d = await wallDetail('site', 'site123')
const issued = d.panels.filter((p) => p.status === 'issued')
console.log('   待签收:', issued.length)
await installCodes(issued.slice(0, -1).map((p) => p.code))
// 同位置重复扫码 → 幂等提示
await page.fill('input.scan-input', issued[0].code)
await page.click('button:has-text("签收")')
await page.waitForTimeout(600)
const dupToast = await page.locator('.toast').last().textContent().catch(() => '')
console.log('   重复扫码提示:', dupToast.slice(0, 70))
await shot('w10-install-dupscan')

// ---------------------------------------------------------------- 9. 现场少一块 → 补做闭环
step('9. installer：现场少一块 → 补做件裁切/出件/签收 → 任务关闭')
const lastPanel = issued[issued.length - 1]
await login('installer', 'installer123')
await page.goto(B + '/walls/1/install', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await page.locator(`tr:has-text("${lastPanel.code}") button:has-text("现场少一块")`).click()
await page.waitForTimeout(900)
d = await wallDetail()
const repl = d.panels.find((p) => p.remake_of_id === lastPanel.id)
console.log('   补做件:', repl.code, '状态:', repl.status, '来源板:', repl.board_tag)
await shot('w11-missing-remake')
await cutAllPending()
await issueCodes([repl.code])
await installCodes([repl.code])
d = await wallDetail()
console.log('   最终进度:', JSON.stringify(d.progress))
console.log('   补做任务状态:', d.remake_tasks[0]?.status)
await shot('w12-completed')

// ---------------------------------------------------------------- 10. 板片下钻
step('10. 板片下钻：裁件图 + 几何片 + 剩料 + 面积守恒')
await page.locator('tbody tr td.num').first().click()
await page.waitForTimeout(700)
await shot('w13-panel-drilldown')

if (errs.length) {
  console.log('BROWSER ERRORS:')
  errs.forEach((e) => console.log('  ' + e))
}
await browser.close()
console.log(errs.length ? 'WALL FLOW DONE (with browser errors)' : 'WALL FLOW OK')
process.exit(errs.length ? 1 : 0)
