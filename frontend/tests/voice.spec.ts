import { expect, test } from '@playwright/test'

test('microphone audio reaches the agent, plays a reply, and survives reconnect', async ({ page }) => {
  await page.addInitScript(() => {
    let track: MediaStreamTrack | undefined
    let replyPlaying = false
    let replyFrames = 0
    const getUserMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async constraints => {
      const stream = await getUserMedia(constraints)
      track = stream.getAudioTracks()[0]
      return stream
    }
    const replyStarted = () => {
      replyPlaying = true
      document.documentElement.setAttribute('data-test-mic-muted', String(track?.enabled === false))
      document.documentElement.setAttribute('data-test-audio-played', 'yes')
    }
    const OriginalSocket = window.WebSocket
    window.WebSocket = class extends OriginalSocket {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        if (url.toString().endsWith('/api/v1/voice/ws')) {
          window.addEventListener('disconnect-voice-test', () => this.close(4000), { once: true })
        }
      }
      send(data: string | ArrayBufferLike | Blob | ArrayBufferView) {
        if (replyPlaying && data instanceof ArrayBuffer) {
          document.documentElement.setAttribute('data-test-reply-frames', String(++replyFrames))
        }
        super.send(data)
      }
    }
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = async function () {
      this.addEventListener('ended', () => { replyPlaying = false }, { once: true })
      this.addEventListener('pause', () => { replyPlaying = false }, { once: true })
      await play.call(this)
      replyStarted()
    }
    const speak = window.speechSynthesis.speak.bind(window.speechSynthesis)
    window.speechSynthesis.speak = phrase => {
      phrase.addEventListener('start', replyStarted)
      phrase.addEventListener('end', () => { replyPlaying = false })
      phrase.addEventListener('error', () => { replyPlaying = false })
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
  await expect(page.locator('html')).toHaveAttribute('data-test-mic-muted', 'true')
  const timings = page.getByRole('region', { name: 'Last reply latency' })
  await expect(timings.locator('dd').last()).toHaveText(/\d+ ms/)
  await expect(timings.locator('div').filter({ hasText: 'Playback startup' }).locator('dd')).toHaveText(/\d+(\.\d+)? ms/)
  if (process.env.VOICE_BROWSER_SCREENSHOT) {
    await page.screenshot({ path: process.env.VOICE_BROWSER_SCREENSHOT, fullPage: true })
  }

  await page.getByRole('button', { name: 'Pause', exact: true }).click()
  await expect(page.getByRole('status')).toHaveText('Paused')
  expect(await page.locator('html').getAttribute('data-test-reply-frames')).toBeNull()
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
