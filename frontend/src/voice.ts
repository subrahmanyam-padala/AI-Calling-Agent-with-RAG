export type VoiceConfig = {
  consent_version: string
  stt_provider: string
  stt_model: string | null
  tts_provider: string
  tts_language: string | null
  provider_profile: string
  enabled: boolean
  unavailable_reason: string | null
  processors: string[]
}

export type Proposal =
  | { kind?: never; id: string; property_name: string; unit_number: string; starts_at: string; ends_at: string }
  | { kind: 'cancellation'; id: string; appointment_id: string; starts_at: string }
export type Citation = { filename: string; chunk_id: string; page: number | null }
export type Line = { id: string; role: 'user' | 'assistant' | 'tool'; content: string; citations?: Citation[] }
export type Timing = { transcription_ms: number | null; agent_ms: number; synthesis_ms: number | null; total_ms: number }
export type Phase = 'idle' | 'connecting' | 'listening' | 'speech_detected' | 'transcribing' | 'working' | 'speaking' | 'paused' | 'reconnecting' | 'ending' | 'ended'

type ServerEvent =
  | { type: 'session'; conversation_id: string; resume_token: string; history: Line[]; pending_confirmation: Proposal | null; paused: boolean }
  | { type: 'state'; status: Phase }
  | { type: 'transcript'; request_id: string; text: string }
  | { type: 'transcript_partial'; request_id: string; text: string }
  | { type: 'turn'; turn: { request_id: string; reply: string; citations: Citation[]; pending_confirmation: Proposal | null } }
  | { type: 'speech'; request_id: string; text: string; mime_type: string | null; audio: string | null }
  | { type: 'interrupted'; request_id: string }
  | ({ type: 'latency'; request_id: string } & Timing)
  | { type: 'error'; code: string; message: string }
  | { type: 'ended'; summary: string }

type CallCallbacks = {
  phase: (state: Phase) => void
  history: (lines: Line[]) => void
  line: (line: Line) => void
  preview: (text: string, requestId?: string) => void
  proposal: (proposal: Proposal | null) => void
  timing: (timing: Timing) => void
  playback: (latency: number | null) => void
  error: (message: string) => void
  ended: (summary: string) => void
}

const ECHO_DRAIN_MS = 300
const unavailable = 'Audio playback is unavailable. You can read the reply in the transcript.'

export class BrowserCall {
  private connection?: WebSocket
  private context?: AudioContext
  private stream?: MediaStream
  private worklet?: AudioWorkletNode
  private player?: HTMLAudioElement
  private playbackUrl?: string
  private playbackId?: string
  private lastPlaybackId?: string
  private echoTimer?: number
  private echoBlockedUntil = 0
  private playbackWatchdog?: number
  private voiceLoadTimer?: number
  private onVoicesChanged?: () => void
  private captureEpoch = 0
  private captureEnabled = false
  private captureSettings?: MediaTrackSettings
  private resume?: { conversation_id: string; resume_token: string }
  private retryTimer?: number
  private reconnects = 0
  private closed = false
  private accepted = false
  private paused = false
  private ending = false

  constructor(private config: VoiceConfig, private ui: CallCallbacks) {}

  async start() {
    this.ui.phase('connecting')
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error('Microphone access requires HTTPS or localhost.')
      const context = new AudioContext({ sampleRate: 16000 })
      this.context = context
      await context.resume()
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
      if (this.closed) {
        stream.getTracks().forEach(track => track.stop())
        return
      }
      this.stream = stream
      this.captureSettings = stream.getAudioTracks()[0]?.getSettings()
      this.enableMic(false)
      if (context.sampleRate !== 16000) throw new Error('This browser could not open a 16 kHz audio stream.')
      await context.audioWorklet.addModule('/pcm-worklet.js')
      if (this.closed) return
      this.worklet = new AudioWorkletNode(context, 'pcm-capture', { channelCount: 1, channelCountMode: 'explicit' })
      context.createMediaStreamSource(stream).connect(this.worklet).connect(context.destination)
      let audioInterrupted = false
      this.worklet.port.onmessage = ({ data }: MessageEvent<{ pcm: ArrayBuffer; epoch: number }>) => {
        const socket = this.connection
        if (!this.captureEnabled || data.epoch !== this.captureEpoch || socket?.readyState !== WebSocket.OPEN) {
          audioInterrupted = false
          return
        }
        if (socket.bufferedAmount >= 32000) {
          audioInterrupted = true
          return
        }
        if (audioInterrupted) {
          this.send({ type: 'reset_audio' })
          audioInterrupted = false
        }
        socket.send(data.pcm)
      }
      stream.getAudioTracks()[0]?.addEventListener('ended', () => {
        if (!this.closed) {
          this.setPaused(true)
          this.ui.error('The microphone disconnected. End this call and start again after reconnecting it.')
        }
      })
      window.speechSynthesis?.getVoices()
      this.connect()
    } catch (error) {
      if (this.closed) return
      const message = error instanceof DOMException && error.name === 'NotAllowedError'
        ? 'Microphone permission was denied. Allow access in your browser, then start the call again.'
        : error instanceof DOMException && error.name === 'NotFoundError'
          ? 'No microphone was found. Connect one and start the call again.'
          : error instanceof Error ? error.message : 'The microphone could not be opened.'
      this.fail(message)
    }
  }

  setPaused(paused: boolean) {
    this.paused = paused
    if (paused) {
      this.stopPlayback()
      this.ui.preview('')
    }
    this.enableMic(!paused && this.accepted)
    this.send({ type: paused ? 'pause' : 'resume' })
    this.ui.phase(paused ? 'paused' : 'listening')
  }

  confirm(confirmationId: string) {
    this.send({ type: 'confirm_viewing', request_id: crypto.randomUUID(), confirmation_id: confirmationId })
  }

  interruptReply() {
    if (this.playbackId) this.finishPlayback(this.playbackId)
  }

  end() {
    this.ending = true
    this.enableMic(false)
    this.stopPlayback()
    this.ui.phase('ending')
    this.send({ type: 'end' })
  }

  close() {
    this.closed = true
    window.clearTimeout(this.retryTimer)
    this.stopPlayback()
    this.enableMic(false)
    this.connection?.close()
    this.stream?.getTracks().forEach(track => track.stop())
    this.worklet?.disconnect()
    if (this.context && this.context.state !== 'closed') void this.context.close().catch(() => undefined)
  }

  private connect() {
    if (this.closed) return
    const url = new URL('/api/v1/voice/ws', location.href)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const socket = new WebSocket(url)
    this.connection = socket
    const handshake = window.setTimeout(() => { if (!this.accepted) socket.close() }, 12000)
    socket.onopen = () => this.send({
      type: 'start', consent: true, consent_version: this.config.consent_version,
      provider_profile: this.config.provider_profile,
      capture: { encoding: 'pcm_s16le', sample_rate: 16000, channels: 1, frame_ms: 20,
        device_sample_rate: this.captureSettings?.sampleRate, echo_cancellation: this.captureSettings?.echoCancellation },
      ...this.resume, paused: this.paused || this.ending,
    })
    socket.onmessage = ({ data }) => {
      if (this.closed || socket !== this.connection) return
      this.receive(JSON.parse(data) as ServerEvent)
    }
    socket.onclose = ({ code }) => {
      window.clearTimeout(handshake)
      if (this.closed || socket !== this.connection) return
      this.accepted = false
      this.ui.preview('')
      this.enableMic(false)
      this.stopPlayback()
      if (code === 1008) {
        this.close()
        this.ui.phase('idle')
        return
      }
      if (!this.resume || this.reconnects >= 4) {
        this.fail(this.resume ? 'Reconnection failed. Start a new call when the service is available.' : 'Could not connect to the voice service.')
        return
      }
      this.ui.phase('reconnecting')
      this.retryTimer = window.setTimeout(() => this.connect(), 500 * 2 ** this.reconnects++)
    }
  }

  private receive(event: ServerEvent) {
    switch (event.type) {
      case 'session':
        this.accepted = true
        this.reconnects = 0
        this.resume = { conversation_id: event.conversation_id, resume_token: event.resume_token }
        this.ui.history(event.history)
        this.ui.proposal(event.pending_confirmation)
        this.ui.error('')
        if (this.ending) this.end()
        else {
          this.paused = event.paused
          this.enableMic(!this.paused)
          this.ui.phase(this.paused ? 'paused' : 'listening')
        }
        break
      case 'state':
        if (event.status === 'listening' || event.status === 'speech_detected') this.ui.preview('')
        if (!this.ending && (!this.paused || event.status === 'paused')) this.ui.phase(event.status)
        break
      case 'transcript_partial':
        if (!this.paused && !this.ending) this.ui.preview(event.text, event.request_id)
        break
      case 'transcript':
        this.ui.error('')
        this.ui.preview('', event.request_id)
        this.ui.line({ id: `${event.request_id}:user`, role: 'user', content: event.text })
        this.ui.playback(null)
        if (!this.ending && !this.paused) this.ui.phase('working')
        break
      case 'turn':
        this.ui.line({ id: `${event.turn.request_id}:assistant`, role: 'assistant', content: event.turn.reply, citations: event.turn.citations })
        this.ui.proposal(event.turn.pending_confirmation)
        break
      case 'speech':
        if (!this.paused && !this.ending) this.play(event)
        break
      case 'interrupted':
        if (this.playbackId === event.request_id) this.finishPlayback(event.request_id)
        break
      case 'latency':
        this.ui.timing(event)
        break
      case 'error':
        this.ui.preview('')
        this.ui.error(event.message)
        if (event.code === 'end_failed') {
          this.ending = false
          this.paused = true
          this.ui.phase('paused')
        }
        break
      case 'ended':
        this.ui.preview('')
        this.close()
        this.ui.proposal(null)
        this.ui.ended(event.summary)
        this.ui.phase('ended')
    }
  }

  private play(event: Extract<ServerEvent, {type: 'speech'}>) {
    // Ignore duplicate delivery, including during the echo drain after interruption.
    if (event.request_id === this.lastPlaybackId) return
    this.lastPlaybackId = event.request_id
    this.stopPlayback()
    this.playbackId = event.request_id
    this.enableMic(false)
    this.ui.phase('speaking')
    const startedAt = performance.now()
    const started = () => {
      if (this.playbackId === event.request_id) this.ui.playback(performance.now() - startedAt)
    }
    const done = (error?: string) => this.finishPlayback(event.request_id, error)
    this.playbackWatchdog = window.setTimeout(() => done(unavailable), 90_000)
    if (event.audio && event.mime_type) {
      const samples = Uint8Array.from(atob(event.audio), char => char.charCodeAt(0))
      this.playbackUrl = URL.createObjectURL(new Blob([samples], { type: event.mime_type }))
      const player = new Audio(this.playbackUrl)
      this.player = player
      player.addEventListener('playing', started, { once: true })
      player.onended = () => done()
      player.onerror = () => done(unavailable)
      void player.play().catch(() => done(unavailable))
      return
    }
    const synthesis = window.speechSynthesis
    if (!synthesis) {
      done(unavailable)
      return
    }
    const speak = (waitForVoices: boolean) => {
      if (this.playbackId !== event.request_id) return
      const available = synthesis.getVoices().filter(voice => voice.localService)
      if (!available.length && waitForVoices) {
        this.onVoicesChanged = () => speak(false)
        synthesis.addEventListener('voiceschanged', this.onVoicesChanged, { once: true })
        this.voiceLoadTimer = window.setTimeout(() => speak(false), 1000)
        return
      }
      this.clearVoiceWait()
      this.speakLocal(event.text, available, started, done)
    }
    speak(true)
  }

  private speakLocal(text: string, available: SpeechSynthesisVoice[], started: () => void, done: (error?: string) => void) {
    const language = this.config.tts_language?.toLowerCase()
    const voice = language
      ? available.find(item => item.lang.toLowerCase() === language)
      : available.find(item => item.lang.toLowerCase().startsWith('en')) ?? available[0]
    if (!voice) {
      done(language
        ? `Enable a local ${this.config.tts_language} speech voice in your device settings to hear replies. You can read the reply in the transcript.`
        : unavailable)
      return
    }
    const phrase = new SpeechSynthesisUtterance(text)
    phrase.voice = voice
    phrase.lang = voice.lang
    phrase.onstart = started
    phrase.onend = () => done()
    phrase.onerror = () => done(unavailable)
    try {
      window.speechSynthesis.speak(phrase)
    } catch {
      done(unavailable)
    }
  }

  private clearVoiceWait() {
    window.clearTimeout(this.voiceLoadTimer)
    if (this.onVoicesChanged) window.speechSynthesis.removeEventListener('voiceschanged', this.onVoicesChanged)
    this.onVoicesChanged = undefined
  }

  private stopPlayback() {
    this.clearVoiceWait()
    window.clearTimeout(this.echoTimer)
    window.clearTimeout(this.playbackWatchdog)
    const wasPlaying = this.playbackId !== undefined
    if (wasPlaying) this.echoBlockedUntil = performance.now() + ECHO_DRAIN_MS
    this.playbackId = undefined
    if (wasPlaying && !this.player) window.speechSynthesis?.cancel()
    this.player?.pause()
    this.player = undefined
    if (this.playbackUrl) URL.revokeObjectURL(this.playbackUrl)
    this.playbackUrl = undefined
  }

  private finishPlayback(requestId: string, error?: string) {
    if (this.playbackId !== requestId) return
    this.stopPlayback()
    this.echoTimer = window.setTimeout(() => {
      if (!this.accepted || this.closed || this.paused || this.ending) return
      this.send({ type: 'playback_done', request_id: requestId })
      this.enableMic(true)
      this.ui.phase('listening')
      if (error) this.ui.error(error)
    }, ECHO_DRAIN_MS)
  }

  private enableMic(enabled: boolean) {
    if (enabled) {
      const drainRemaining = this.echoBlockedUntil - performance.now()
      if (drainRemaining > 0) {
        window.clearTimeout(this.echoTimer)
        this.echoTimer = window.setTimeout(() => {
          if (this.accepted && !this.paused && !this.ending && !this.closed) this.enableMic(true)
        }, drainRemaining)
        return
      }
    }
    this.captureEnabled = enabled
    this.worklet?.port.postMessage({ enabled, epoch: ++this.captureEpoch })
    this.stream?.getAudioTracks().forEach(track => { track.enabled = enabled })
  }

  private send(message: object) {
    if (this.connection?.readyState === WebSocket.OPEN) this.connection.send(JSON.stringify(message))
  }

  private fail(message: string) {
    this.close()
    this.ui.error(message)
    this.ui.phase('idle')
  }
}
