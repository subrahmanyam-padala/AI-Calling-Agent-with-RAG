import { expect, test } from '@playwright/test'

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
