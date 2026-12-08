import { defineConfig } from '@playwright/test'
import { unlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { resolve } from 'node:path'
import { randomUUID } from 'node:crypto'

function microphoneFixture() {
  const file = resolve(tmpdir(), `voice-console-${randomUUID()}.wav`)
  const rate = 16000
  const samples = rate * 7
  const wave = Buffer.alloc(44 + samples * 2)
  wave.write('RIFF', 0)
  wave.writeUInt32LE(wave.length - 8, 4)
  wave.write('WAVEfmt ', 8)
  wave.writeUInt32LE(16, 16)
  wave.writeUInt16LE(1, 20)
  wave.writeUInt16LE(1, 22)
  wave.writeUInt32LE(rate, 24)
  wave.writeUInt32LE(rate * 2, 28)
  wave.writeUInt16LE(2, 32)
  wave.writeUInt16LE(16, 34)
  wave.write('data', 36)
  wave.writeUInt32LE(samples * 2, 40)
  for (let index = rate / 2; index < rate * 1.4; index++) {
    wave.writeInt16LE(Math.round(5500 * Math.sin(2 * Math.PI * 180 * index / rate)), 44 + index * 2)
  }
  writeFileSync(file, wave)
  process.once('exit', () => { try { unlinkSync(file) } catch { /* Temporary fixture is outside the project. */ } })
  return file
}

const microphoneAudio = process.env.VOICE_BROWSER_AUDIO ? resolve(process.env.VOICE_BROWSER_AUDIO) : microphoneFixture()

export default defineConfig({
  testDir: './tests',
  workers: 1,
  timeout: 35000,
  use: {
    baseURL: process.env.VOICE_UI_URL ?? 'http://127.0.0.1:5173',
    channel: process.env.VOICE_BROWSER_CHANNEL || undefined,
    permissions: ['microphone'],
    launchOptions: {
      args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
        `--use-file-for-fake-audio-capture=${microphoneAudio}`],
    },
  },
})
