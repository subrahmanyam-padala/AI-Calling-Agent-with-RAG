import { expect, test } from '@playwright/test'

test('microphone audio reaches the agent, plays a reply, and survives reconnect', async ({ page }) => {
  await page.addInitScript(() => {
    const OriginalSocket = window.WebSocket
    window.WebSocket = class extends OriginalSocket {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        if (url.toString().endsWith('/api/v1/voice/ws')) {
          window.addEventListener('disconnect-voice-test', () => this.close(4000), { once: true })
        }
      }
    }
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = async function () {
      await play.call(this)
      document.documentElement.setAttribute('data-test-audio-played', 'yes')
    }
    const speak = window.speechSynthesis.speak.bind(window.speechSynthesis)
    window.speechSynthesis.speak = phrase => {
      phrase.addEventListener('start', () => document.documentElement.setAttribute('data-test-audio-played', 'yes'))
      speak(phrase)
    }
  })

  await page.goto('/')
  const start = page.getByRole('button', { name: 'Start call' })
  await expect(start).toBeDisabled()
  await page.getByRole('checkbox').check()
  await start.click()
  const transcript = page.getByRole('log')
  await expect(transcript.getByText(/rent at cedar court/i).first()).toBeVisible({ timeout: 17000 })
  await expect(transcript.getByText(/INR 36,500\.00/i).first()).toBeVisible({ timeout: 12000 })
  await expect(page.locator('html')).toHaveAttribute('data-test-audio-played', 'yes')
  const timings = page.getByRole('region', { name: 'Last reply latency' })
  await expect(timings.locator('dd').last()).toHaveText(/\d+ ms/)
  await expect(timings.locator('div').filter({ hasText: 'Playback startup' }).locator('dd')).toHaveText(/\d+(\.\d+)? ms/)
  if (process.env.VOICE_BROWSER_SCREENSHOT) {
    await page.screenshot({ path: process.env.VOICE_BROWSER_SCREENSHOT, fullPage: true })
  }

  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  await expect(page.getByRole('status')).toHaveText('Paused')
  await page.evaluate(() => window.dispatchEvent(new Event('disconnect-voice-test')))
  await expect(page.getByRole('status')).toHaveText('Reconnecting')
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeEnabled()
  await expect(transcript.getByText(/INR 36,500\.00/i).first()).toBeVisible()
  await page.getByRole('button', { name: 'Resume', exact: true }).click()
  await page.getByRole('button', { name: 'End call' }).click()
  await expect(page.getByRole('heading', { name: 'Call summary' })).toBeVisible()
  await expect(page.getByRole('status')).toHaveText('Call ended')
})

test('denied microphone permission returns the console to a retryable state', async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('Denied', 'NotAllowedError') }
  })
  await page.goto('/')
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Start call' }).click()
  await expect(page.getByRole('alert')).toContainText('Microphone permission was denied')
  await expect(page.getByRole('button', { name: 'Start call' })).toBeEnabled()
})
