// Screenshots of the demo instance (demo.sh, seed.py), for the website and presentations
// (features.md names what each shows and for whom).
// Usage: node shots.mjs [base URL]   (default http://localhost:3001)
// Only the names given in SHOTS (comma-separated) are taken, e.g. SHOTS=chat,probe.
//
// Each shot logs in as its user, opens its page, brings it into the state shown (a citation
// clicked, a menu open, a probe run) and saves the part that `crop` names into
// out/features/<name>.png, light, at twice the pixel density. A shot marked `website` is also
// saved whole, as a browser in light and in dark colour scheme shows it, into
// out/website/<name>-light.png and -dark.png. Nothing is saved in the app, apart from what
// running a probe or opening a page records anyway, and the document searches the search shots run
// (saved in Anna's history; the same search again updates the saved one).

import { mkdir, readFile } from 'node:fs/promises'
import { chromium } from 'playwright'

const [base = 'http://localhost:3001'] = process.argv.slice(2)
const out = new URL('./out/', import.meta.url).pathname
const only = process.env.SHOTS?.split(',')
const password = process.env.DEMO_PASSWORD
if (!password) throw new Error('DEMO_PASSWORD is not set (the LDAP test directory password)')
const seed = JSON.parse(await readFile(new URL('./out/demo/seed.json', import.meta.url), 'utf8').catch(() => '{}'))
const conversation = (name) => `/c/${seed.conversations?.[name]}` // undefined until seed.py has asked

const ANNA = 'anna' // Anna Muster, quality engineer (group qm)
const CARLA = 'carla' // Carla Admin (lancy-admins)
const BEN = 'ben' // Ben Beispiel (group hr: the safety data sheets), asks in German

// Margin around the cropped part, in CSS pixels.
const PAD = 12

const nav = (page) => page.locator('main > nav')
const column = (page) => page.locator('main > section')
const panel = (page) => page.locator('main > aside')
// A page's content in its section, without the empty space below it.
const content = (page) => column(page).locator(':scope > div').first()
// The chat's composer: the last part of a section with a header (the chat page's); in a search, that is the results.
const composer = (page) => page.locator('main > section:has(> header) > *:last-child:has(textarea)')
const turns = (page) => column(page).locator('div.max-w-\\[760px\\] > div')
const chips = (page) => column(page).locator('button.bg-primary\\/10')
const tab = (page, name) => page.getByRole('tab', { name }).or(page.getByRole('button', { name, exact: true })).first().click()

// A document search run from the search box, its results shown.
async function searchFor(page, query) {
  const box = page.getByPlaceholder('Search words, a question or a document number')
  await box.fill(query)
  await box.press('Enter')
  await page.getByText(/documents? from/).waitFor({ timeout: 60_000 })
  await page.waitForTimeout(800)
}

// The change notice and the work instruction's revision B checked in the results.
async function chooseTwo(page) {
  for (const name of [/ECN-2026-016/, /WI-SRV-011.*RevB/]) {
    await column(page).locator('article').filter({ hasText: name }).first().locator('input[type=checkbox]').check()
  }
  await page.waitForTimeout(400)
}

// An object's page with its timeline, on the knowledge base seed.py gives the objects.
const object = (type, key) => `/entities/${type}/${key}?kb=parts`
const track = (page) => page.getByRole('group', { name: 'The last two years' })
async function timeline(page) {
  await track(page).waitFor({ timeout: 30_000 })
  await page.waitForTimeout(500)
}

// A conversation's answers are loaded and rendered.
async function answers(page) {
  await chips(page).first().waitFor({ timeout: 30_000 })
  await page.waitForTimeout(500)
}

// One entry per shot: the user, the page, `prepare` for the state shown, and `crop`, the
// element or elements whose bounding box is saved; `maxHeight` ends a crop that would reach the
// bottom of the window; `pad` its margin where a neighbour is closer than PAD; `width`, `height` the window where 1440×900 does not fit the part shown.
const shots = [
  // Answers you can check
  {
    name: 'chat',
    website: true,
    user: ANNA,
    path: conversation('belt-grossmann'),
    // The follow-up "Which instrument did the technician use there?" at the top, its first
    // citation clicked: its passage in the panel, framed.
    prepare: async (page) => {
      await answers(page)
      await turns(page).nth(2).evaluate((e) => e.scrollIntoView({ block: 'start' }))
      await turns(page).nth(2).locator('button.bg-primary\\/10').first().click()
    },
    crop: (page) => page.locator('main'),
  },
  {
    name: 'claims',
    user: ANNA,
    path: conversation('table'),
    height: 1400,
    prepare: answers,
    crop: (page) => turns(page).first(),
  },
  {
    name: 'citation-focus',
    user: ANNA,
    path: conversation('belt-grossmann'),
    prepare: async (page) => {
      await answers(page)
      await chips(page).nth(1).click()
    },
    crop: (page) => panel(page),
    maxHeight: 640,
  },
  {
    name: 'viewer',
    user: ANNA,
    path: conversation('belt-grossmann'),
    prepare: async (page) => {
      await answers(page)
      await chips(page).first().click()
      await panel(page).getByRole('link', { name: 'Show in the document' }).first().click()
      await page.waitForURL(/\/view\//)
      await page.waitForLoadState('networkidle')
      await page.waitForTimeout(1500)
    },
    crop: (page) => page.locator('main'),
  },
  {
    name: 'insufficient',
    user: ANNA,
    path: conversation('insufficient'),
    height: 1400,
    prepare: answers,
    crop: (page) => turns(page).first(),
  },
  {
    name: 'follow-ups',
    user: ANNA,
    path: conversation('belt-grossmann'),
    height: 1000,
    // "Which instrument did the technician use there?": "there" is Fleischwaren Grossmann, named
    // two turns earlier.
    prepare: answers,
    crop: (page) => turns(page).nth(2),
  },
  {
    name: 'agent',
    user: ANNA,
    path: conversation('seal-lindenhof'),
    height: 2000,
    // The last follow-up of the chain ("Which instrument measures the density of these seals …"),
    // which the agent searched further for; its searches expanded.
    prepare: async (page) => {
      await answers(page)
      await turns(page).nth(3).getByRole('button', { name: /search/ }).first().click()
    },
    crop: (page) => turns(page).nth(3),
  },
  {
    name: 'superseded',
    user: ANNA,
    path: conversation('superseded'),
    height: 1100,
    prepare: answers,
    crop: (page) => [turns(page).first(), panel(page)],
  },
  {
    name: 'filters',
    user: ANNA,
    path: '/',
    // A new chat on the machine documentation, its filter menu open.
    prepare: async (page) => {
      await page.getByRole('button', { name: 'Filters' }).click()
      await page.waitForTimeout(300)
    },
    height: 1100,
    crop: (page) => [page.getByRole('dialog', { name: 'Filters' }), composer(page)],
  },
  {
    name: 'kb-picker',
    user: ANNA,
    path: '/',
    prepare: async (page) => {
      await composer(page).getByText('Machine documentation').click()
      await page.waitForTimeout(300)
    },
    crop: (page) => [page.getByRole('listbox'), composer(page)],
  },
  {
    name: 'history',
    user: ANNA,
    path: conversation('belt-grossmann'),
    prepare: answers,
    crop: (page) => nav(page),
  },
  // Document search
  {
    name: 'search',
    website: true,
    user: ANNA,
    path: '/search',
    // The documents found for the belt tension, the change notice selected: its passages in the panel.
    prepare: async (page) => {
      await searchFor(page, 'toothed belt tension frequency KS 350')
      await column(page).getByRole('button', { name: /ECN-2026-016/ }).first().click()
      await page.waitForTimeout(800)
    },
    crop: (page) => [column(page), panel(page)],
  },
  {
    name: 'search-choose',
    user: ANNA,
    path: '/search',
    // Two documents checked to ask about: the bar that starts the question.
    prepare: async (page) => {
      await searchFor(page, 'toothed belt tension frequency KS 350')
      await chooseTwo(page)
    },
    crop: (page) => column(page),
    maxHeight: 900,
  },
  {
    name: 'ask-documents',
    user: ANNA,
    path: '/search',
    // The new inquiry about the two documents, before its question: the scope and whether it is read in full.
    prepare: async (page) => {
      await searchFor(page, 'toothed belt tension frequency KS 350')
      await chooseTwo(page)
      await page.getByRole('button', { name: 'Ask about these documents' }).click()
      await page.waitForURL((url) => url.pathname === '/')
      await page.getByText(/read in full|Too long to read/).waitFor({ timeout: 30_000 })
      await page.waitForTimeout(500)
    },
    crop: (page) => composer(page),
  },
  // Objects from the ERP
  {
    name: 'timeline',
    website: true,
    user: ANNA,
    path: object('project', 'M47119'),
    // The return of 2025 chosen (one mark with the complaint a week before it): the events of its
    // order marked on the track.
    prepare: async (page) => {
      await timeline(page)
      await track(page).locator('button[title*="Return, 38 pcs"]').click()
    },
    crop: (page) => page.locator('main'),
  },
  {
    name: 'timeline-lanes',
    user: ANNA,
    path: object('project', 'M47119'),
    height: 1500,
    // 2025: the order, its delivery, the complaint and the return beside the documents about them.
    prepare: timeline,
    crop: (page) => page.getByRole('region', { name: '2025' }),
    pad: 6,
  },
  {
    name: 'timeline-years',
    user: ANNA,
    path: object('project', 'M47119'),
    height: 1500,
    // The year lines alone, all closed: quantities, sales, orders and documents per year.
    prepare: async (page) => {
      await timeline(page)
      for (const year of ['2026', '2025']) await page.getByRole('region', { name: year }).getByRole('button', { expanded: true }).first().click()
    },
    crop: (page) => ['2026', '2023'].map((year) => page.getByRole('region', { name: year })),
  },
  {
    name: 'search-objects',
    website: true,
    user: ANNA,
    path: '/search?kb=parts',
    // The order number leads to the part and the customer it was for.
    prepare: (page) => searchFor(page, 'SO-2025-88412 leakage'),
    crop: (page) => column(page),
  },
  {
    name: 'mention',
    user: ANNA,
    path: '/?kb=parts',
    // Typing @ in the composer offers the objects to ask about.
    prepare: async (page) => {
      await composer(page).getByRole('textbox').fill('@M47')
      await page.getByRole('option').first().waitFor()
      await page.waitForTimeout(300)
    },
    crop: (page) => [page.getByRole('listbox'), composer(page)],
  },
  // Explorer
  {
    name: 'probe',
    user: ANNA,
    path: '/explore',
    height: 1100,
    prepare: async (page) => {
      await page.getByPlaceholder('A question or search words').fill('toothed belt tension frequency KS 350')
      await page.getByRole('button', { name: 'Search', exact: true }).click()
      await page.locator('main').getByText('8D-2026-011').first().waitFor({ timeout: 60_000 })
    },
    crop: (page) => content(page),
  },
  {
    name: 'chunks',
    user: ANNA,
    path: '/explore',
    height: 1100,
    prepare: async (page) => {
      await tab(page, 'Chunks')
      await page.getByPlaceholder('Part of a file name').fill('8D-2026-011')
      await page.getByText('8D-2026-011', { exact: false }).nth(1).click()
      await page.waitForTimeout(1000)
    },
    crop: (page) => content(page),
  },
  {
    name: 'kb-stats',
    user: ANNA,
    path: '/explore',
    height: 1200,
    prepare: async (page) => {
      await tab(page, 'Statistics')
      await page.waitForTimeout(1500)
    },
    crop: (page) => content(page),
  },
  // Batch analysis
  {
    name: 'batch',
    website: true,
    user: ANNA,
    path: '/batch',
    prepare: async (page) => {
      await page.getByText('8D reports 2026').first().click()
      await page.waitForTimeout(1000)
    },
    crop: (page) => content(page),
  },
  {
    name: 'question-sets',
    user: ANNA,
    path: '/batch',
    height: 1100,
    // The five 8D reports picked and the saved set "8D review" loaded, not started.
    prepare: async (page) => {
      await tab(page, 'New analysis')
      await page.getByPlaceholder('Part of a file name').fill('8D-')
      await page.getByText(/^Select all \d+$/).click()
      await page.getByText('Load a question set').click()
      await page.getByRole('option', { name: '8D review' }).click()
      await page.waitForTimeout(500)
    },
    crop: (page) => content(page),
  },
  {
    name: 'batch-direct',
    user: ANNA,
    path: '/batch',
    height: 1100,
    prepare: async (page) => {
      await page.getByText('SOP summaries').first().click()
      await page.waitForTimeout(1000)
    },
    crop: (page) => content(page),
  },
  // Administration
  { name: 'admin-kbs', user: CARLA, path: '/admin', crop: (page) => content(page) },
  {
    name: 'admin-filters',
    user: CARLA,
    path: '/admin',
    height: 1300,
    // The machine documentation open: its groups, reranker instruction and filters.
    prepare: (page) => page.getByRole('button', { name: /Machine documentation/ }).click(),
    crop: (page) => page.locator('div.rounded-xl', { has: page.getByRole('button', { name: /Machine documentation/ }) }).last(),
  },
  {
    name: 'admin-entities',
    user: CARLA,
    path: '/admin/entities',
    height: 1300,
    // Down to the briefs; the table of objects below them is left out.
    crop: (page) => [content(page).getByRole('heading', { name: 'Entities', exact: true }), content(page).locator(':scope > div.rounded-xl').nth(2)],
  },
  { name: 'admin-documents', user: CARLA, path: '/admin/documents', height: 1100, crop: (page) => content(page) },
  { name: 'admin-tokens', user: CARLA, path: '/admin/tokens', crop: (page) => content(page) },
  { name: 'admin-stats', website: true, user: CARLA, path: '/admin/stats', height: 1100, crop: (page) => content(page) },
  { name: 'admin-general', user: CARLA, path: '/admin/general', crop: (page) => content(page) },
  { name: 'admin-log', user: CARLA, path: '/admin/log', height: 1100, crop: (page) => content(page) },
  { name: 'admin-retention', user: CARLA, path: '/admin/retention', height: 1100, crop: (page) => content(page) },
  {
    name: 'admin-login',
    user: CARLA,
    path: '/admin/directory',
    height: 1200,
    // The fictional company's Active Directory typed in, not saved: the demo's own directory
    // settings name a development host.
    prepare: async (page) => {
      const values = ['ldaps://dc.kandria-foodtec.example:636', '{username}@kandria-foodtec.example',
        'DC=kandria-foodtec,DC=example', 'sAMAccountName', 'displayName', '',
        'CN=Lancy-Admins,OU=Groups,DC=kandria-foodtec,DC=example']
      const inputs = content(page).locator('input[type=text], input:not([type])')
      for (const [i, value] of values.entries()) await inputs.nth(i).fill(value)
      await content(page).locator('textarea').first().fill('')
    },
    crop: (page) => content(page),
  },
  // For everyone
  {
    name: 'german',
    user: BEN,
    path: conversation('german'),
    lang: 'de',
    prepare: answers,
    crop: (page) => page.locator('main'),
  },
]

// The bounding box of the elements, with a margin, within the window and no taller than
// `maxHeight`.
async function box(page, crop, { maxHeight = Infinity, pad = PAD } = {}) {
  // A chat page's composer stays at the bottom, over the turns: a crop ends above it.
  // (A crop that includes the composer is left whole.)
  const below = (await composer(page).count()) ? await composer(page).boundingBox() : null
  // The first element at the top of its scrolling container, where it does not fit the window
  // as it is scrolled (a chat opens at its newest turn).
  const first = [crop].flat()[0]
  const start = await first.boundingBox()
  if (start && (start.y < 0 || start.y + start.height > page.viewportSize().height)) {
    // Twice: the chat's own scroll to its newest answer can land after the first.
    for (let i = 0; i < 2; i++) {
      await first.evaluate((e) => e.scrollIntoView({ block: 'start' }))
      await page.waitForTimeout(800)
    }
  }
  const boxes = []
  for (const el of [crop].flat()) {
    const b = await el.boundingBox()
    if (!b) throw new Error(`Nothing to crop: ${el} is not visible`)
    boxes.push(b)
  }
  const { width, height } = page.viewportSize()
  const x = Math.max(0, Math.min(...boxes.map((b) => b.x)) - pad)
  const y = Math.max(0, Math.min(...boxes.map((b) => b.y)) - pad)
  const right = Math.min(width, Math.max(...boxes.map((b) => b.x + b.width)) + pad)
  const covered = below && boxes.every((b) => b.y < below.y) ? below.y : height
  const bottom = Math.min(height, covered, y + maxHeight, Math.max(...boxes.map((b) => b.y + b.height)) + pad)
  return { x, y, width: right - x, height: bottom - y }
}

// A page as the shot's user sees it, in the colour scheme given, brought into the state shown.
async function open(browser, shot, scheme, deviceScaleFactor) {
  const context = await browser.newContext({
    viewport: { width: shot.width ?? 1440, height: shot.height ?? 900 },
    deviceScaleFactor,
    colorScheme: scheme,
  })
  const res = await context.request.post(`${base}/api/v1/auth/login`, { data: { username: shot.user, password } })
  if (!res.ok()) throw new Error(`Login as ${shot.user} failed: ${res.status()}`)
  await context.addInitScript((lang) => localStorage.setItem('lancy.lang', lang), shot.lang ?? 'en')
  const page = await context.newPage()
  await page.goto(`${base}${shot.path}`)
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(500)
  if (shot.prepare) {
    await shot.prepare(page)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(500)
  }
  return { context, page }
}

await mkdir(`${out}features`, { recursive: true })
await mkdir(`${out}website`, { recursive: true })
const browser = await chromium.launch()
let failed = 0
try {
  for (const shot of shots.filter((s) => !only || only.includes(s.name))) {
    try {
      const { context, page } = await open(browser, shot, 'light', 2)
      await page.screenshot({ path: `${out}features/${shot.name}.png`, clip: await box(page, shot.crop(page), shot) })
      await context.close()
      console.log(`features/${shot.name}.png`)
      if (shot.website) {
        for (const scheme of ['light', 'dark']) {
          const { context, page } = await open(browser, { ...shot, height: 900 }, scheme, 1)
          await page.screenshot({ path: `${out}website/${shot.name}-${scheme}.png` })
          await context.close()
          console.log(`website/${shot.name}-${scheme}.png`)
        }
      }
    } catch (e) {
      failed++
      console.error(`${shot.name}: ${e.message.split('\n')[0]}`)
    }
  }
} finally {
  await browser.close()
}
process.exit(failed ? 1 : 0)
