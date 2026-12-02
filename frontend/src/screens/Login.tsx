import { useEffect, useState } from 'react'
import { ApiError, Unauthorized, login, getAuthMethods, type AuthMethods } from '../lib/api'
import { SignIn } from '../jm'

/**
 * Sign in: Google for a person, and the operator passphrase as a quiet
 * link — it is for support and recovery, and a login screen that offers it
 * first teaches everyone to share one secret. Only what /api/auth/methods
 * offers at this address is drawn: Google alone on the public address of a
 * Google-only tenant, and one sentence where neither is offered. Sign in
 * with Apple is the iPhone app's; the web has no Apple button.
 */
interface Props {
  onAuthenticated: () => void
}

type Mode = 'start' | 'operator'

const GOOGLE_FAILED = "That Google account isn't on this Jarvis. Ask the owner to add your email, or try another account."

export default function Login({ onAuthenticated }: Props) {
  const [methods, setMethods] = useState<AuthMethods | null>(null)
  const [error, setError] = useState<string | null>(() =>
    new URLSearchParams(window.location.search).get('signin') === 'failed' ? GOOGLE_FAILED : null,
  )
  const [busy, setBusy] = useState(false)
  // A failed attempt remounts the form so the passphrase clears, keeping the mode.
  const [attempt, setAttempt] = useState(0)
  const [mode, setMode] = useState<Mode | undefined>(undefined)

  useEffect(() => {
    if (new URLSearchParams(window.location.search).has('signin')) window.history.replaceState(null, '', '/')
    void getAuthMethods().then(setMethods)
  }, [])

  async function submit(input: { secret: string }) {
    if (busy) return
    setError(null)
    setBusy(true)
    try {
      await login(input.secret)
      onAuthenticated()
    } catch (err) {
      // A 401 here means a wrong passphrase, not an expired session.
      if (err instanceof Unauthorized) setError("That passphrase didn't work.")
      else if (err instanceof ApiError) setError(err.message)
      else setError('Something went wrong. Try again.')
      setMode('operator')
      setAttempt((n) => n + 1)
    } finally {
      setBusy(false)
    }
  }

  if (methods === null) {
    return (
      <main className="grid min-h-[100dvh] place-items-center bg-jm-bg">
        <span className="sr-only">Loading</span>
      </main>
    )
  }

  return (
    <SignIn
      key={attempt}
      className="min-h-[100dvh]"
      google={methods.google}
      apple={methods.apple}
      operatorAccess={methods.passphrase}
      onGoogle={() => {
        window.location.href = '/api/auth/google/start'
      }}
      onSubmit={(input) => void submit(input)}
      busy={busy}
      error={error}
      onModeChange={(m) => {
        setMode(m)
        setError(null)
      }}
      defaultMode={mode}
    />
  )
}
