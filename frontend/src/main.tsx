import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AdminApp } from './admin'
import { BrowserCall, type Line, type Phase, type Proposal, type Timing, type VoiceConfig } from './voice'
import './styles.css'

const phaseLabels: Record<Phase, string> = {
  idle: 'Ready to call', connecting: 'Connecting', listening: 'Listening', speech_detected: 'Hearing you',
  transcribing: 'Transcribing', working: 'Checking your request', speaking: 'Agent speaking · mic muted', paused: 'Paused',
  reconnecting: 'Reconnecting', ending: 'Ending call', ended: 'Call ended',
}

const waveform = [9, 17, 27, 38, 22, 48, 65, 41, 26, 54, 74, 52, 32, 47, 61, 37, 22, 31, 15, 8]

function App() {
  const client = useRef<BrowserCall | null>(null)
  const bottom = useRef<HTMLDivElement | null>(null)
  const [config, setConfig] = useState<VoiceConfig | null>(null)
  const [consent, setConsent] = useState(false)
  const [phase, setPhase] = useState<Phase>('idle')
  const [lines, setLines] = useState<Line[]>([])
  const [preview, setPreview] = useState<{ text: string; requestId?: string } | null>(null)
  const [proposal, setProposal] = useState<Proposal | null>(null)
  const [timing, setTiming] = useState<Timing | null>(null)
  const [playback, setPlayback] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [summary, setSummary] = useState('')
  const [confirming, setConfirming] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    fetch('/api/v1/voice/config', { signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error('Voice service unavailable')
      return response.json()
    }).then(setConfig).catch(() => {
      if (!controller.signal.aborted) setError('Could not load the voice service. Check the API and reload this page.')
    })
    return () => { controller.abort(); client.current?.close() }
  }, [])

  useEffect(() => { bottom.current?.scrollIntoView({ block: 'nearest' }) }, [lines, preview, proposal, summary])

  function start() {
    if (!config || !consent) return
    client.current?.close()
    setLines([])
    setPreview(null)
    setSummary('')
    setTiming(null)
    setPlayback(null)
    setProposal(null)
    setConfirming(false)
    setError('')
    client.current = new BrowserCall(config, {
      phase: setPhase,
      history: setLines,
      line: line => setLines(previous => previous.some(item => item.id === line.id) ? previous : [...previous, line]),
      preview: (text, requestId) => setPreview(previous => {
        if (text) return { text, requestId }
        return !requestId || previous?.requestId === requestId ? null : previous
      }),
      proposal: value => { setProposal(value); setConfirming(false) },
      timing: setTiming,
      playback: setPlayback,
      error: value => { setError(value); setConfirming(false) },
      ended: setSummary,
    })
    void client.current.start()
  }

  const ready = phase === 'idle' || phase === 'ended'
  const active = !ready && !['connecting', 'ending', 'reconnecting'].includes(phase)
  const moving = active && phase !== 'paused'

  return (
    <main>
      <header className="topbar">
        <div className="brand"><span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>Real Estate Voice Agent</div>
        <div className="voice-nav">{config && <span className="mode" title={config.stt_model ?? undefined}>{config.stt_provider === 'mock' ? 'Mock microphone mode' :
          config.stt_provider === 'disabled' ? 'Voice disabled' : `${config.stt_provider === 'deepgram' ? 'Deepgram' : 'Offline'} transcription`}</span>}
          <a href="/admin">Administrator</a></div>
      </header>

      <section className="intro">
        <h1>Property calls</h1>
        <p>Ask about rent, availability, policies, or a property viewing.</p>
      </section>

      <div className="workspace">
        <section className="call-panel" aria-labelledby="call-heading">
          <h2 id="call-heading">Voice call</h2>
          <div className="call-status" role="status"><span className={moving ? 'online' : ''} />{phaseLabels[phase]}</div>
          <div className={`waveform${moving ? ' moving' : ''}`} aria-hidden="true">
            {waveform.map((height, index) => <i key={index} style={{ height, animationDelay: `${index * 45}ms` }} />)}
          </div>
          {ready && (
            <div className="consent">
              <label><input type="checkbox" checked={consent} onChange={event => setConsent(event.currentTarget.checked)} />
                <span>I agree to microphone processing and transcript storage.</span>
              </label>
              <p>The app stores transcripts and summaries. Audio is processed in memory.</p>
              {config?.processors.map(processor => <p key={processor}>{processor}</p>)}
              {config?.stt_provider === 'mock' && <p>Speak after starting. Mock mode substitutes a rent question for each utterance.</p>}
            </div>
          )}
          <div className="controls">
            {ready ? <button className="primary" onClick={start} disabled={!consent || !config?.enabled}>Start call</button> : <>
              {phase === 'speaking' && <button className="secondary" onClick={() => client.current?.interruptReply()}>Interrupt reply</button>}
              <button className="secondary" disabled={!active} onClick={() => client.current?.setPaused(phase !== 'paused')}>
                {phase === 'paused' ? 'Resume' : 'Pause'}
              </button>
              <button className="end" disabled={phase === 'ending' || phase === 'connecting'} onClick={() => client.current?.end()}>End call</button>
            </>}
          </div>
          {config && !config.enabled && <p className="error" role="status">{config.unavailable_reason ?? 'Browser calling is currently disabled.'}</p>}
          {error && <p className="error" role="alert">{error}</p>}
          <section className="timing" aria-label="Last reply latency">
            <h3>Last reply latency</h3>
            <dl>
              <div><dt>Transcription</dt><dd>{displayMs(timing?.transcription_ms)}</dd></div>
              <div><dt>Agent</dt><dd>{displayMs(timing?.agent_ms)}</dd></div>
              <div><dt>Speech generation</dt><dd>{displayMs(timing?.synthesis_ms)}</dd></div>
              <div><dt>Playback startup</dt><dd>{displayMs(playback)}</dd></div>
              <div className="total"><dt>Server total</dt><dd>{displayMs(timing?.total_ms)}</dd></div>
            </dl>
          </section>
        </section>

        <section className="transcript-panel" aria-labelledby="transcript-heading">
          <header><h2 id="transcript-heading">Transcript</h2><span>{lines.length} {lines.length === 1 ? 'message' : 'messages'}</span></header>
          <div className="transcript-content" role="log" aria-label="Live transcript" aria-live="polite">
            {lines.length === 0 && !preview && <div className="empty"><span className="empty-mark" aria-hidden="true">···</span><p>Speech and replies will appear here once the call starts.</p></div>}
            {lines.map(line => <article key={line.id} className={`message ${line.role}`}>
              <h3>{line.role === 'user' ? 'You · final transcript' : 'Agent'}</h3>
              <p>{line.content}</p>
              {line.citations?.map((source, index) => <span className="source" key={`${source.chunk_id}:${index}`}>
                {source.filename}{source.page ? ` · page ${source.page}` : ''}
              </span>)}
            </article>)}
            {preview && <article className="message user" aria-live="off"><h3>You · draft transcript</h3><p>{preview.text}</p></article>}
            {proposal && <article className="proposal">
              <h3>{proposal.kind === 'cancellation' ? 'Cancel viewing' : 'Confirm viewing'}</h3>
              {proposal.kind === 'cancellation'
                ? <p>Viewing reference {proposal.appointment_id}</p>
                : <p>{proposal.property_name} · Unit {proposal.unit_number}</p>}
              <p><time dateTime={proposal.starts_at}>{new Date(proposal.starts_at).toLocaleString()}</time></p>
              <button className="secondary" disabled={!moving || confirming} onClick={() => {
                setConfirming(true)
                client.current?.confirm(proposal.id)
              }}>{proposal.kind === 'cancellation' ? 'Confirm cancellation' : 'Confirm appointment'}</button>
            </article>}
            {summary && <article className="proposal"><h3>Call summary</h3><p>{summary}</p></article>}
            <div ref={bottom} />
          </div>
        </section>
      </div>
    </main>
  )
}

function displayMs(value?: number | null) {
  return value === undefined || value === null ? '—' : `${value.toFixed(value < 10 ? 1 : 0)} ms`
}

createRoot(document.getElementById('root')!).render(location.pathname.startsWith('/admin') ? <AdminApp /> : <App />)
