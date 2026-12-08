import { expect, test } from '@playwright/test'
import { randomUUID } from 'node:crypto'

test('administrator manages knowledge, a property, a viewing, and agent history', async ({ page }) => {
  const password = process.env.VOICE_TEST_ADMIN_PASSWORD
  test.skip(!password, 'Set VOICE_TEST_ADMIN_PASSWORD for the isolated admin integration test.')
  test.setTimeout(90_000)
  const headers = { 'X-Admin-Request': '1' }
  const suffix = randomUUID().slice(0, 8)
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'Administrator sign-in' })).toBeVisible()
  expect((await page.request.get('/api/v1/admin/analytics')).status()).toBe(401)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()

  await page.getByRole('button', { name: 'Knowledge', exact: true }).click()
  await page.getByLabel('PDF, TXT, or Markdown').setInputFiles({
    name: `policy-${suffix}.txt`, mimeType: 'text/plain',
    buffer: Buffer.from(`The standard security deposit is one month of base rent. Fixture ${suffix}.`),
  })
  await page.getByRole('button', { name: 'Upload document' }).click()
  await expect(page.getByRole('cell', { name: `policy-${suffix}.txt` })).toBeVisible({ timeout: 25_000 })
  await page.getByLabel('Question').fill('How much is the standard security deposit?')
  await page.getByRole('button', { name: 'Check answer' }).click()
  await expect(page.locator('.answer-preview')).toContainText('one month', { timeout: 25_000 })
  page.once('dialog', dialog => dialog.accept())
  await page.getByRole('row', { name: new RegExp(`policy-${suffix}`) }).getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByRole('cell', { name: `policy-${suffix}.txt` })).toHaveCount(0)

  await page.getByRole('button', { name: 'Properties', exact: true }).click()
  await page.getByRole('button', { name: 'Add property' }).click()
  await page.getByLabel('Name', { exact: true }).fill(`Harbor Court ${suffix}`)
  await page.getByLabel('Slug').fill(`harbor-court-${suffix}`)
  await page.getByLabel('City', { exact: true }).fill('Hyderabad')
  await page.getByLabel('Neighborhood').fill('Kondapur')
  await page.getByLabel('Description').fill('A fictional integration-test property.')
  await page.getByRole('button', { name: 'Save property' }).click()
  await page.getByLabel('Unit number').fill('H-101')
  await page.getByLabel('Area in square feet').fill('900')
  await page.getByLabel('Monthly rent').fill('38000')
  await page.getByRole('button', { name: 'Save unit' }).click()
  await page.getByLabel('Availability status').selectOption('available')
  await page.getByLabel('Available from (local time)').fill('2025-01-01T10:00')
  await page.getByRole('button', { name: 'Save availability' }).click()
  await expect(page.getByRole('row', { name: /H-101.*available/ })).toBeVisible()

  const catalog = await (await page.request.get(`/api/v1/properties?q=${suffix}`)).json()
  const property = await (await page.request.get(`/api/v1/properties/${catalog.items[0].id}`)).json()
  const starts = new Date(Date.now() + 48 * 3600_000)
  const booking = await page.request.post('/api/v1/appointments', { headers, data: {
    unit_id: property.units[0].id, customer: { name: `Dashboard Viewer ${suffix}`, email: `fixture-${suffix}@example.com` },
    starts_at: starts.toISOString(), ends_at: new Date(starts.getTime() + 1800_000).toISOString(),
  } })
  expect(booking.status()).toBe(201)
  await page.getByRole('button', { name: 'Appointments', exact: true }).click()
  const viewing = page.getByRole('row', { name: new RegExp(`Dashboard Viewer ${suffix}`) })
  page.once('dialog', dialog => dialog.accept())
  await viewing.getByRole('button', { name: 'Cancel viewing' }).click()
  await expect(viewing.getByText('cancelled', { exact: true })).toBeVisible()

  const call = await (await page.request.post('/api/v1/conversations', { headers })).json()
  const price = await page.request.post(`/api/v1/conversations/${call.id}/turns`, {
    headers, data: { request_id: randomUUID(), message: 'What is the rent at Cedar Court?' },
  })
  expect((await price.json()).action.name).toBe('get_pricing')
  await page.getByRole('button', { name: 'Conversations', exact: true }).click()
  await page.getByRole('row', { name: /Completed 1 pricing check/ }).first().getByRole('button').click()
  await expect(page.getByRole('heading', { name: 'Transcript', exact: true })).toBeVisible()
  await expect(page.getByText('get pricing', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Administrator sign-in' })).toBeVisible()
})
