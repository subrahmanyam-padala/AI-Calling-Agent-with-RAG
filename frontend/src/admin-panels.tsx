import { useState, type FormEvent, type ReactNode } from 'react'
import { adminApi, useApi } from './admin-api'
import { Notice, PageTitle, Pager, formatLabel } from './admin-components'

type RecordId = { id: string }
type DocumentRow = RecordId & { filename: string; content_type: string; chunk_count: number; created_at: string }
type PropertyRow = RecordId & { name: string; city: string; neighborhood: string; slug: string }
type Unit = RecordId & { unit_number: string; bedrooms: number; area_sqft: number; monthly_rent: string; currency: string }
type Availability = { id: string; status: string | null; available_from: string | null }
type PropertyDetail = PropertyRow & { description: string; amenities: string[]; units: Unit[] }
type Appointment = RecordId & { property_name: string; unit_number: string; customer_name: string; customer_email: string; starts_at: string; ends_at: string; status: string }
type Ticket = RecordId & { status: string }
type Conversation = RecordId & { channel: string; started_at: string; ended_at: string | null; summary: string | null; support: Ticket | null }
type Message = RecordId & { role: string; content: string; created_at: string }
type Turn = { number: number; intent: string; action: { name: string; outcome: string; duration_ms: number; error_code: string | null } | null }
type KnowledgeAnswer = { answer: string; citations: { chunk_id: string; filename: string; page: number | null }[] }

function messageDate(date: string) { return new Date(date).toLocaleString() }
function localInputDate(date?: string | null) {
  if (!date) return ''
  const value = new Date(date)
  return new Date(value.getTime() - value.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

function useOperation() {
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<{ message: string; error: boolean } | null>(null)
  async function run(operation: () => Promise<string>) {
    setBusy(true)
    setNotice(null)
    try { setNotice({ message: await operation(), error: false }) }
    catch (failure) { setNotice({ message: (failure as Error).message, error: true }) }
    finally { setBusy(false) }
  }
  return { busy, run, feedback: notice && <Notice error={notice.error}>{notice.message}</Notice> }
}

function Table({ columns, rows }: { columns: string[]; rows: { id: string; cells: ReactNode[] }[] }) {
  if (!rows.length) return <p className="admin-muted">No records in this view.</p>
  return <div className="table-scroll"><table><thead><tr>{columns.map(column => <th key={column}>{column}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.id}>{row.cells.map((cell, index) => <td key={index}>{cell}</td>)}</tr>)}</tbody></table></div>
}

export function Knowledge() {
  const [offset, setOffset] = useState(0)
  const [answer, setAnswer] = useState<KnowledgeAnswer | null>(null)
  const docs = useApi<DocumentRow[]>(`/admin/documents?offset=${offset}`)
  const op = useOperation()
  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const body = new FormData(form)
    void op.run(async () => {
      const receipt = await adminApi<{ duplicate: boolean; chunk_count: number }>('/knowledge/documents', 'POST', body)
      form.reset(); docs.refresh()
      return receipt.duplicate ? 'This document is already indexed.' : `Indexed ${receipt.chunk_count} chunks.`
    })
  }
  function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const question = new FormData(event.currentTarget).get('question')
    setAnswer(null)
    void op.run(async () => { setAnswer(await adminApi('/knowledge/answer', 'POST', { question })); return 'Question checked.' })
  }
  return <><PageTitle title="Knowledge" />{op.feedback}
    <div className="overview-panels">
      <section className="admin-card"><h2>Index a document</h2><form onSubmit={upload}>
        <label>PDF, TXT, or Markdown<input name="file" type="file" accept=".pdf,.txt,.md" required /></label>
        <button className="admin-primary" disabled={op.busy}>Upload document</button></form></section>
      <section className="admin-card"><h2>Check a knowledge answer</h2><form onSubmit={ask}>
        <label>Question<input name="question" required minLength={3} maxLength={400} placeholder="How much is the security deposit?" /></label>
        <button className="admin-primary" disabled={op.busy}>Check answer</button></form>
        {answer && <div className="answer-preview"><p>{answer.answer}</p>{answer.citations.map(citation =>
          <span className="status-chip" key={citation.chunk_id}>{citation.filename}{citation.page ? ` · page ${citation.page}` : ''}</span>)}</div>}
      </section>
    </div>
    <section className="admin-card"><h2>Indexed documents</h2>{docs.error && <Notice error>{docs.error}</Notice>}
      <Table columns={['Document', 'Chunks', 'Indexed', 'Actions']} rows={(docs.data ?? []).map(doc => ({ id: doc.id,
        cells: [doc.filename, doc.chunk_count, messageDate(doc.created_at), <button className="admin-danger" disabled={op.busy} onClick={() => {
          if (window.confirm(`Delete ${doc.filename} and its indexed chunks?`)) void op.run(async () => {
            await adminApi(`/admin/documents/${doc.id}`, 'DELETE'); docs.refresh(); return 'Document deleted.'
          })
        }}>Delete</button>],
      }))} /><Pager offset={offset} count={docs.data?.length ?? 0} change={setOffset} />
    </section></>
}

export function Properties() {
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const [unitId, setUnitId] = useState<string | null>(null)
  const catalog = useApi<{ items: PropertyRow[] }>(`/properties?limit=30&offset=${offset}`)
  const details = useApi<PropertyDetail>(selected ? `/properties/${selected}` : null)
  const availability = useApi<{ units: Availability[] }>(selected ? `/properties/${selected}/availability` : null)
  const op = useOperation()
  const property = details.data
  const unit = property?.units.find(item => item.id === unitId)
  const current = availability.data?.units.find(item => item.id === unitId)

  function savedProperty(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    void op.run(async () => {
      const payload = { ...values, amenities: String(values.amenities).split('\n').map(item => item.trim()).filter(Boolean) }
      const saved = await adminApi<PropertyDetail>(`/admin/properties${selected ? `/${selected}` : ''}`, selected ? 'PUT' : 'POST', payload)
      catalog.refresh(); details.refresh(); setSelected(saved.id); setEditing(false)
      return 'Property saved.'
    })
  }

  function savedUnit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    void op.run(async () => {
      const saved = await adminApi<Unit>(unit ? `/admin/units/${unit.id}` : `/admin/properties/${selected}/units`, unit ? 'PUT' : 'POST', {
        ...values, bedrooms: Number(values.bedrooms), area_sqft: Number(values.area_sqft),
      })
      details.refresh(); availability.refresh(); setUnitId(saved.id)
      return 'Unit saved.'
    })
  }

  function savedAvailability(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const body = new FormData(event.currentTarget)
    const date = String(body.get('available_from') ?? '')
    const status = body.get('status')
    void op.run(async () => {
      await adminApi(`/admin/units/${unitId}/availability`, 'PUT', {
        status, available_from: status === 'available' && date ? new Date(date).toISOString() : null,
      })
      availability.refresh(); return 'Availability saved.'
    })
  }

  return <><PageTitle title="Properties"><button className="admin-primary" onClick={() => {
    setSelected(null); setUnitId(null); setEditing(true)
  }}>Add property</button></PageTitle>{op.feedback}
    <section className="admin-card"><h2>Property catalog</h2>{catalog.error && <Notice error>{catalog.error}</Notice>}
      <Table columns={['Property', 'City', 'Neighborhood']} rows={(catalog.data?.items ?? []).map(row => ({ id: row.id,
        cells: [<button className="admin-link" aria-pressed={selected === row.id} onClick={() => {
          setSelected(row.id); setUnitId(null); setEditing(false)
        }}>{row.name}</button>, row.city, row.neighborhood],
      }))} /><Pager offset={offset} count={catalog.data?.items.length ?? 0} change={setOffset} />
    </section>

    {editing && (!selected || property) && <section className="admin-card"><h2>{selected ? 'Edit property' : 'New property'}</h2>
      <form key={selected ?? 'new'} onSubmit={savedProperty} className="admin-fields">
        <label>Name<input name="name" defaultValue={property?.name} required maxLength={160} /></label>
        <label>Slug<input name="slug" defaultValue={property?.slug} required maxLength={80} pattern="[a-z0-9]+(?:-[a-z0-9]+)*" /></label>
        <label>City<input name="city" defaultValue={property?.city} required maxLength={100} /></label>
        <label>Neighborhood<input name="neighborhood" defaultValue={property?.neighborhood} required maxLength={100} /></label>
        <label>Description<textarea name="description" defaultValue={property?.description} required maxLength={4000} /></label>
        <label>Amenities, one per line<textarea name="amenities" defaultValue={property?.amenities.join('\n')} /></label>
        <div className="admin-inline"><button className="admin-primary" disabled={op.busy}>Save property</button>
          <button type="button" className="admin-neutral" onClick={() => setEditing(false)}>Cancel</button></div>
      </form></section>}

    {details.error && <Notice error>{details.error}</Notice>}
    {property && !editing && <section className="admin-card"><div className="admin-section-head"><h2>{property.name}</h2><div className="admin-inline">
      <button className="admin-neutral" onClick={() => setEditing(true)}>Edit property</button>
      <button className="admin-danger" disabled={op.busy} onClick={() => {
        if (window.confirm(`Delete ${property.name}?`)) void op.run(async () => {
          await adminApi(`/admin/properties/${property.id}`, 'DELETE'); setSelected(null); catalog.refresh(); return 'Property deleted.'
        })
      }}>Delete property</button></div></div>
      {availability.error && <Notice error>{availability.error}</Notice>}
      <Table columns={['Unit', 'Bedrooms', 'Monthly rent', 'Availability']} rows={property.units.map(item => ({ id: item.id,
        cells: [<button className="admin-link" aria-pressed={unitId === item.id} onClick={() => setUnitId(item.id)}>{item.unit_number}</button>,
          item.bedrooms, `${item.currency} ${item.monthly_rent}`, formatLabel(availability.data?.units.find(row => row.id === item.id)?.status ?? 'unknown')],
      }))} />
      <div className="admin-split">
        <form className="admin-fields" onSubmit={savedUnit} key={unitId ?? 'add-unit'}>
          <h3>{unit ? 'Edit unit' : 'Add unit'}</h3>
          <label>Unit number<input name="unit_number" defaultValue={unit?.unit_number} required maxLength={30} /></label>
          <label>Bedrooms<input name="bedrooms" type="number" defaultValue={unit?.bedrooms ?? 1} min={0} max={20} required /></label>
          <label>Area in square feet<input name="area_sqft" type="number" defaultValue={unit?.area_sqft} min={1} required /></label>
          <label>Monthly rent<input name="monthly_rent" type="number" defaultValue={unit?.monthly_rent} min="0.01" step="0.01" required /></label>
          <label>Currency<input name="currency" pattern="[A-Z]{3}" defaultValue={unit?.currency ?? 'INR'} required /></label>
          <div className="admin-inline"><button className="admin-primary" disabled={op.busy}>Save unit</button>{unit &&
            <button type="button" className="admin-neutral" onClick={() => setUnitId(null)}>New unit</button>}</div>
        </form>
        {unit && <form onSubmit={savedAvailability} key={`${unit.id}-${current?.status}-${current?.available_from}`}>
          <h3>Set availability</h3><label>Availability status<select name="status" defaultValue={current?.status ?? 'occupied'}>
            {['available', 'reserved', 'occupied', 'maintenance'].map(status => <option key={status}>{status}</option>)}</select></label>
          <label>Available from (local time)<input name="available_from" type="datetime-local" defaultValue={localInputDate(current?.available_from)} /></label>
          <div className="admin-inline"><button className="admin-primary" disabled={op.busy}>Save availability</button>
            <button type="button" className="admin-danger" disabled={op.busy} onClick={() => {
              if (window.confirm(`Delete unit ${unit.unit_number}?`)) void op.run(async () => {
                await adminApi(`/admin/units/${unit.id}`, 'DELETE'); setUnitId(null); details.refresh(); availability.refresh(); return 'Unit deleted.'
              })
            }}>Delete unit</button></div>
        </form>}
      </div>
    </section>}
  </>
}

export function Appointments() {
  const [offset, setOffset] = useState(0)
  const [status, setStatus] = useState('')
  const appointments = useApi<Appointment[]>(`/admin/appointments?offset=${offset}${status ? `&status=${status}` : ''}`)
  const op = useOperation()
  return <><PageTitle title="Appointments"><select aria-label="Appointment status" value={status} onChange={event => {
    setOffset(0); setStatus(event.target.value)
  }}><option value="">All statuses</option><option value="confirmed">Confirmed</option><option value="cancelled">Cancelled</option></select></PageTitle>
    {op.feedback}<section className="admin-card">{appointments.error && <Notice error>{appointments.error}</Notice>}
      <Table columns={['Property and unit', 'Customer', 'Viewing start', 'Status', 'Actions']} rows={(appointments.data ?? []).map(row => ({ id: row.id,
        cells: [`${row.property_name} · ${row.unit_number}`, <>{row.customer_name}<small>{row.customer_email}</small></>, messageDate(row.starts_at),
          <span className="status-chip">{row.status}</span>, row.status === 'confirmed' && <button className="admin-danger" disabled={op.busy} onClick={() => {
            if (window.confirm('Cancel this viewing?')) void op.run(async () => {
              await adminApi(`/admin/appointments/${row.id}/cancel`, 'POST'); appointments.refresh(); return 'Appointment cancelled.'
            })
          }}>Cancel viewing</button>],
      }))} /><Pager offset={offset} count={appointments.data?.length ?? 0} change={setOffset} />
    </section></>
}

export function Conversations({ days }: { days: number }) {
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<Conversation | null>(null)
  const [transcriptOffset, setTranscriptOffset] = useState(0)
  const [actionsOffset, setActionsOffset] = useState(0)
  const listing = useApi<Conversation[]>(`/admin/conversations?offset=${offset}`)
  const root = selected ? `/conversations/${selected.id}` : null
  const session = useApi<Conversation>(root)
  const transcript = useApi<Message[]>(root && `${root}/messages?limit=30&offset=${transcriptOffset}`)
  const activity = useApi<Turn[]>(root && `${root}/actions?limit=30&offset=${actionsOffset}`)
  const op = useOperation()
  return <><PageTitle title="Conversations"><button className="admin-neutral" disabled={op.busy} onClick={() => {
    if (window.confirm(`Purge conversations inactive for more than ${days} days?`)) void op.run(async () => {
      const result = await adminApi<{ deleted: number }>('/admin/conversations/purge', 'POST')
      setSelected(null); setOffset(0); listing.refresh(); return `Deleted ${result.deleted} expired conversations.`
    })
  }}>Purge expired</button></PageTitle>
    <p className="admin-muted">Conversation retention is {days} days.</p>{op.feedback}
    <section className="admin-card">{listing.error && <Notice error>{listing.error}</Notice>}
      <Table columns={['Started', 'Channel', 'Status', 'Summary']} rows={(listing.data ?? []).map(row => ({ id: row.id,
        cells: [<button className="admin-link" onClick={() => { setSelected(row); setTranscriptOffset(0); setActionsOffset(0) }}>{messageDate(row.started_at)}</button>,
          formatLabel(row.channel), row.ended_at ? 'Closed' : 'Open', row.summary || 'No turns recorded'],
      }))} /><Pager offset={offset} count={listing.data?.length ?? 0} change={setOffset} />
    </section>
    {selected && <section className="admin-card"><div className="admin-section-head"><h2>Conversation details</h2>
      <button className="admin-danger" disabled={op.busy} onClick={() => {
        if (window.confirm('Delete this conversation, its transcript, and tool activity?')) void op.run(async () => {
          await adminApi(`/admin/conversations/${selected.id}`, 'DELETE'); setSelected(null); listing.refresh(); return 'Conversation deleted.'
        })
      }}>Delete conversation</button></div>
      {session.error && <Notice error>{session.error}</Notice>}
      {session.data?.summary && <p>{session.data.summary}</p>}
      {session.data?.support && <div className="admin-inline"><span>Human support is {session.data.support.status}.</span>
        {session.data.support.status === 'queued' && <button className="admin-neutral" onClick={() => void op.run(async () => {
          await adminApi(`/admin/escalations/${session.data!.support!.id}/resolve`, 'POST'); session.refresh(); return 'Support request resolved.'
        })}>Resolve support request</button>}</div>}
      <div className="overview-panels admin-detail-panels">
        <section><h3>Transcript</h3>{transcript.error && <Notice error>{transcript.error}</Notice>}
          <div className="admin-transcript">{(transcript.data ?? []).map(row => <article key={row.id}>
            <strong className="capitalize">{row.role}</strong><p>{row.content}</p></article>)}</div>
          <Pager offset={transcriptOffset} count={transcript.data?.length ?? 0} change={setTranscriptOffset} />
        </section>
        <section><h3>Agent activity</h3>{activity.error && <Notice error>{activity.error}</Notice>}
          <Table columns={['Turn', 'Intent', 'Outcome', 'Elapsed']} rows={(activity.data ?? []).map(row => ({ id: String(row.number),
            cells: [row.number, formatLabel(row.intent), row.action ? `${formatLabel(row.action.outcome)}${row.action.error_code ? ` · ${formatLabel(row.action.error_code)}` : ''}` : 'No tool run',
              row.action ? `${row.action.duration_ms} ms` : '—'],
          }))} /><Pager offset={actionsOffset} count={activity.data?.length ?? 0} change={setActionsOffset} />
        </section>
      </div>
    </section>}
  </>
}
