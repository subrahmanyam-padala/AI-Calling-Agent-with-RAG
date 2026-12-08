import { chromium, expect } from '@playwright/test'
import { mkdir, mkdtemp, readdir, rmdir, unlink } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve } from 'node:path'

const baseURL = process.env.VOICE_UI_URL ?? 'http://127.0.0.1:5173'
const input = process.env.VOICE_BROWSER_AUDIO
const password = process.env.VOICE_TEST_ADMIN_PASSWORD
if (!input || !password) throw new Error('Provide a synthetic microphone WAV and the isolated demo administrator password.')

const assets = resolve(import.meta.dirname, '../../docs/media')
await mkdir(assets, { recursive: true })
const staging = await mkdtemp(resolve(tmpdir(), 'real-estate-demo-'))
const browser = await chromium.launch({
  channel: process.env.VOICE_BROWSER_CHANNEL || undefined,
  args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
    `--use-file-for-fake-audio-capture=${resolve(input)}`],
})

try {
  const context = await browser.newContext({
    baseURL, permissions: ['microphone'], viewport: { width: 1280, height: 800 },
    recordVideo: { dir: staging, size: { width: 1280, height: 800 } },
  })
  const config = await (await context.request.get('/api/v1/voice/config')).json()
  if (config.stt_provider !== 'vosk' || config.tts_provider !== 'browser') {
    throw new Error('The demo recording requires Vosk and device-local speech.')
  }
  const signIn = await context.request.post('/api/v1/admin/login', {
    headers: { 'X-Admin-Request': '1' }, data: { password },
  })
  if (!signIn.ok()) throw new Error('Could not sign in to the demo dashboard.')

  const page = await context.newPage()
  const video = page.video()
  const timings = []
  page.on('websocket', socket => {
    if (!socket.url().endsWith('/api/v1/voice/ws')) return
    socket.on('framereceived', message => {
      if (typeof message.payload !== 'string') return
      const value = JSON.parse(message.payload)
      if (value.type === 'latency') {
        const { transcription_ms, agent_ms, total_ms } = value
        timings.push({ transcription_ms, agent_ms, total_ms })
      }
    })
  })
  await page.goto('/')
  await expect(page.getByText('Offline transcription')).toBeVisible()
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Start call' }).click()
  const log = page.getByRole('log')
  await expect(log.getByText('pricing-rules.md', { exact: true })).toBeVisible({ timeout: 45_000 })
  await expect(log.getByText(/one month of the agreed base rent/i)).toBeVisible()
  await expect(log.getByText(/INR 36,500\.00/)).toBeVisible({ timeout: 50_000 })
  const metrics = page.getByRole('region', { name: 'Last reply latency' })
  await expect(metrics.locator('div').filter({ hasText: 'Playback startup' }).locator('dd')).toHaveText(/\d+(\.\d+)? ms/)
  await page.screenshot({ path: resolve(assets, 'voice-console.png') })
  await page.getByRole('button', { name: 'End call' }).click()
  await expect(page.getByRole('heading', { name: 'Call summary' })).toBeVisible()
  await page.getByRole('link', { name: 'Administrator' }).click()
  await expect(page.getByRole('heading', { name: 'Agent tool outcomes' })).toBeVisible()
  await expect(page.getByText('get pricing', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('search knowledge', { exact: true }).first()).toBeVisible()
  await page.screenshot({ path: resolve(assets, 'dashboard.png') })
  // Give a video viewer time to read the final analytics view.
  await new Promise(done => setTimeout(done, 2000))
  await context.close()
  await video.saveAs(resolve(assets, 'demo.webm'))
  console.log(JSON.stringify({ demo_turns: timings }))
} finally {
  await browser.close()
  for (const entry of await readdir(staging, { withFileTypes: true })) {
    if (entry.isFile() && entry.name.endsWith('.webm')) await unlink(resolve(staging, entry.name))
  }
  await rmdir(staging)
}
