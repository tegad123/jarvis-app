import { useEffect, useState } from 'react'
import { ApiError, Unauthorized, editApprovalEmail, getApprovalEmail, sendApprovalEmail } from '../lib/api'
import { Button, Field } from '../jm'
import type { ApprovalEmail } from '../lib/types'

/**
 * The email Yamin wrote, under the reply that wrote it (GET /api/approvals/{id}/email).
 * Send is that approval's Approve, bound to the revision on screen; Edit replaces the
 * draft while it waits. Only the owner and the person it sends from get the card; for
 * anyone else the server answers 404 and nothing is drawn.
 */

const frame = 'grid gap-jm-3 rounded-jm-lg border border-jm-border bg-jm-panel p-jm-3 text-jm-body-sm text-jm-fg'
const area =
  'min-h-[8rem] w-full resize-y rounded-jm-md border border-jm-border-strong bg-jm-bg p-jm-3 font-jm text-jm-body-sm text-jm-fg outline-none'

function statusLine(e: ApprovalEmail): string | null {
  if (e.status === 'pending') return e.waiting_for_owner ? 'Waiting for the account owner to approve it.' : null
  if (e.status === 'approved') return e.sent ? 'Sent.' : `Approved, but not sent: ${e.outcome ?? 'it failed'}.`
  if (e.status === 'rejected') return 'Not sent: it was turned down.'
  return 'Expired: nobody sent it in time.'
}

export default function EmailCard({ approvalId }: { approvalId: string }) {
  const [email, setEmail] = useState<ApprovalEmail | null | 'loading'>('loading')
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState({ to: '', cc: '', subject: '', body: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    getApprovalEmail(approvalId)
      .then((e) => live && setEmail(e))
      .catch((err) => {
        if (!live) return
        if (!(err instanceof Unauthorized)) setError('Could not load the email.')
        setEmail(null)
      })
    return () => {
      live = false
    }
  }, [approvalId])

  if (email === 'loading') return <div data-testid="email-card" data-state="loading" className={frame}>Loading the email…</div>
  if (email === null) return error ? <div data-testid="email-card" data-state="error" className={frame}>{error}</div> : null

  const act = async (call: () => Promise<ApprovalEmail>) => {
    setBusy(true)
    setError(null)
    try {
      setEmail(await call())
      setEditing(false)
    } catch (err) {
      setError(err instanceof ApiError ? (err.detail ?? err.message) : 'Something went wrong; nothing was sent.')
      if (err instanceof ApiError && err.status === 409) setEmail(await getApprovalEmail(approvalId).catch(() => email))
    } finally {
      setBusy(false)
    }
  }

  const startEdit = () => {
    setForm({ to: email.to, cc: email.cc, subject: email.subject, body: email.body })
    setEditing(true)
  }
  const line = statusLine(email)

  return (
    <div data-testid="email-card" data-state={email.status} className={frame}>
      {editing ? (
        <>
          <Field aria-label="To" value={form.to} onChange={(e) => setForm({ ...form, to: e.target.value })} placeholder="To" />
          <Field aria-label="Cc" value={form.cc} onChange={(e) => setForm({ ...form, cc: e.target.value })} placeholder="Cc (optional)" />
          <Field aria-label="Subject" value={form.subject} onChange={(e) => setForm({ ...form, subject: e.target.value })} placeholder="Subject" />
          <textarea aria-label="Message" className={area} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} />
          <div className="flex gap-jm-2 [&>*]:flex-1">
            <Button
              variant="primary"
              disabled={busy}
              onClick={() => void act(() => editApprovalEmail(approvalId, { rev: email.rev, ...form }))}
            >
              {busy ? 'Saving…' : 'Save'}
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <>
          <div className="grid gap-[2px] text-jm-fg-secondary">
            <span>To: {email.to}</span>
            {email.cc && <span>Cc: {email.cc}</span>}
            {email.reply && <span>Reply in the same thread</span>}
          </div>
          <p className="m-0 text-jm-heading">{email.subject}</p>
          <p className="m-0 whitespace-pre-wrap">{email.body}</p>
          {line && <p className="m-0 text-jm-fg-secondary">{line}</p>}
          {email.can_edit && (
            <div className="flex gap-jm-2 [&>*]:flex-1">
              {email.can_send && (
                <Button variant="primary" disabled={busy} onClick={() => void act(() => sendApprovalEmail(approvalId, email.rev))}>
                  {busy ? 'Sending…' : 'Send'}
                </Button>
              )}
              <Button variant="secondary" disabled={busy} onClick={startEdit}>
                Edit
              </Button>
            </div>
          )}
        </>
      )}
      {error && <p className="m-0 text-jm-error">{error}</p>}
    </div>
  )
}
