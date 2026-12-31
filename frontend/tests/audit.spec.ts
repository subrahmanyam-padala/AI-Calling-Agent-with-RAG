import { expect, test } from '@playwright/test'

test('interrupting a reply resumes input once and ignores duplicate playback', async ({ page }) => {
  await page.addInitScript(() => {
    const getMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    let microphone: MediaStreamTrack
    navigator.mediaDevices.getUserMedia = async constraints => {
      const stream = await getMedia(constraints)
      microphone = stream.getAudioTracks()[0]
      return stream
    }
    const OriginalSocket = window.WebSocket
    window.WebSocket = class extends OriginalSocket {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        this.addEventListener('message', event => {
          if (event.isTrusted && typeof event.data === 'string' && JSON.parse(event.data).type === 'speech') {
            this.dispatchEvent(new MessageEvent('message', { data: event.data }))
          }
        })
      }
      send(data: string | ArrayBufferLike | Blob | ArrayBufferView) {
        if (typeof data === 'string' && JSON.parse(data).type === 'playback_done') {
          document.documentElement.setAttribute('data-drained', String(!microphone.enabled))
        }
        if (data instanceof ArrayBuffer && document.documentElement.hasAttribute('data-drained')) {
          document.documentElement.setAttribute('data-resumed', String(microphone.enabled))
        }
        super.send(data)
      }
    }
    const synthesis = window.speechSynthesis
    let starts = 0
    const started = () => {
      document.documentElement.setAttribute('data-starts', String(++starts))
      document.documentElement.setAttribute('data-muted', String(!microphone.enabled))
    }
    // CI uses a server-generated mock clip. Keep it playing until interruption
    // just as the browser speech double does.
    HTMLMediaElement.prototype.play = async function () {
      started()
      this.dispatchEvent(new Event('playing'))
    }
    synthesis.speak = phrase => {
      started()
      phrase.dispatchEvent(new Event('start'))
    }
  })
  await page.goto('/')
  await page.getByRole('checkbox').check()
  await page.getByText('Start call').click()
  const interrupt = page.getByRole('button', { name: 'Interrupt reply' })
  await expect(interrupt).toBeVisible({ timeout: 22000 })
  await expect(page.locator('html')).toHaveAttribute('data-muted', 'true')
  await interrupt.click()
  await expect(page.locator('html')).toHaveAttribute('data-drained', 'true')
  await expect(page.locator('html')).toHaveAttribute('data-resumed', 'true')
  await expect(page.locator('html')).toHaveAttribute('data-starts', '1')
  await page.getByText('End call').click()
  await expect(page.getByRole('heading', { name: 'Call summary' })).toBeVisible()
})

test('voice settings show a retryable failure and block starting without consent', async ({ page }) => {
  await page.route('**/api/v1/voice/config', route => route.fulfill({ status: 503, json: {} }))
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('Could not load the voice service')
  await page.getByRole('checkbox').check()
  await expect(page.getByRole('button', { name: 'Start call' })).toBeDisabled()
  await page.unroute('**/api/v1/voice/config')
  await page.reload()
  await expect(page.getByRole('log')).toContainText('Speech and replies will appear here')
  await expect(page.getByRole('button', { name: 'Start call' })).toBeDisabled()
  await page.getByRole('checkbox').check()
  await expect(page.getByRole('button', { name: 'Start call' })).toBeEnabled()
})

test('losing the microphone pauses capture and still allows ending the call', async ({ page }) => {
  await page.addInitScript(() => {
    const getMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async constraints => {
      const stream = await getMedia(constraints)
      window.addEventListener('test-device-lost', () => stream.getAudioTracks()[0].dispatchEvent(new Event('ended')))
      return stream
    }
  })
  await page.goto('/')
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: 'Start call' }).click()
  await expect(page.getByRole('status')).toHaveText('Listening')
  await page.evaluate(() => window.dispatchEvent(new Event('test-device-lost')))
  await expect(page.getByRole('alert')).toContainText('microphone disconnected')
  await expect(page.getByRole('status')).toHaveText('Paused')
  await page.getByRole('button', { name: 'End call' }).click()
  await expect(page.getByRole('heading', { name: 'Call summary' })).toBeVisible()
})

test('admin dashboard handles delayed session checks, empty lists and expired authorization', async ({ page }) => {
  const password = process.env.VOICE_TEST_ADMIN_PASSWORD
  test.skip(!password, 'Requires the isolated administrator credential')
  let releaseSession!: () => void
  const delayed = new Promise<void>(resolve => { releaseSession = resolve })
  await page.route('**/api/v1/admin/session', async route => {
    await delayed
    await route.continue()
  }, { times: 1 })
  await page.goto('/admin')
  await expect(page.getByRole('status')).toContainText('Checking session')
  releaseSession()
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
  await page.route('**/api/v1/admin/appointments?*', route => route.fulfill({ json: [] }))
  await page.getByRole('button', { name: 'Appointments', exact: true }).click()
  await expect(page.getByText('No records in this view.')).toBeVisible()
  await page.request.post('/api/v1/admin/logout', { headers: { 'X-Admin-Request': '1' } })
  await page.getByRole('button', { name: 'Knowledge', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Administrator sign-in' })).toBeVisible()
  await expect(page.getByText('Your session expired. Sign in again.')).toBeVisible()
})
