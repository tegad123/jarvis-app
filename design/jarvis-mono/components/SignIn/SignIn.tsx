import { useId, useState, type FormEvent } from 'react'
import { Button } from '../Button/Button'
import { ErrorLine, Field, cx, focus } from '../shared/primitives'

export interface SignInProps {
  onGoogle?: () => void
  /** The operator passphrase, submitted. */
  onSubmit?: (input: { secret: string }) => void
  busy?: boolean
  /** The sentence to show, e.g. "That passphrase didn't work." */
  error?: string | null
  onModeChange?: (mode: 'start' | 'operator') => void
  defaultMode?: 'start' | 'operator'
  defaultSecret?: string
  brand?: string
  /** What /api/auth/methods offers at this address. Left out, Google and operator
   *  access are offered. The server refuses the rest whatever is drawn. */
  google?: boolean
  operatorAccess?: boolean
  /** Sign in with Apple is on for this team. It is the iPhone app's; the web has no Apple button. */
  apple?: boolean
  className?: string
}

const link = cx('cursor-pointer appearance-none justify-self-center rounded-jm-sm border-0 bg-transparent px-jm-1 py-0.5 font-jm underline-offset-[3px] hover:underline', focus)

export function SignIn(p: SignInProps) {
  const id = useId()
  const offersGoogle = p.google ?? true
  const offersOperator = p.operatorAccess ?? true
  const [mode, setMode] = useState<'start' | 'operator'>(p.defaultMode === 'operator' && offersOperator ? 'operator' : 'start')
  const [secret, setSecret] = useState(p.defaultSecret ?? '')
  const [reveal, setReveal] = useState(false)
  const operator = mode === 'operator'

  const go = (next: 'start' | 'operator') => {
    setMode(next)
    setSecret('')
    p.onModeChange?.(next)
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (p.busy || !secret) return
    p.onSubmit?.({ secret })
  }

  const subtitle = operator
    ? 'Operator access — for support and recovery.'
    : offersGoogle
      ? 'Use the Google account your team added.'
      : p.apple
        ? 'This team signs in with Apple, in the Jarvis iPhone app.'
        : 'Nobody can sign in at this address.'

  return (
    <main className={cx('box-border grid min-h-full place-items-center bg-jm-bg px-jm-4 py-jm-12 text-jm-fg', p.className)}>
      <div className="grid w-full max-w-jm-signin gap-jm-3">
        <header className="mb-jm-5 text-center">
          <h1 className="m-0 text-jm-display text-jm-fg">{p.brand ?? 'Jarvis'}</h1>
          <p className="m-0 mt-jm-2 text-jm-body-sm text-jm-fg-secondary">{subtitle}</p>
        </header>

        {!operator && offersGoogle && (
          <Button variant="primary" className="min-h-jm-touch w-full" onClick={p.onGoogle}>
            Continue with Google
          </Button>
        )}

        {operator && (
          <form onSubmit={submit} className="mt-jm-2 grid gap-jm-3">
            <label htmlFor={id} className="sr-only">
              Operator passphrase
            </label>
            <div className="relative">
              <Field
                id={id}
                large
                type={reveal ? 'text' : 'password'}
                autoComplete="current-password"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                value={secret}
                placeholder="Operator passphrase"
                aria-invalid={p.error ? true : undefined}
                aria-describedby={p.error ? `${id}-error` : undefined}
                onChange={(e) => setSecret(e.target.value)}
              />
              <Button
                variant="ghost"
                size="sm"
                icon={reveal ? 'eye-off' : 'eye'}
                tabIndex={-1}
                aria-label={`${reveal ? 'Hide' : 'Show'} passphrase`}
                aria-pressed={reveal}
                onClick={() => setReveal(!reveal)}
                className="absolute right-jm-2 top-1/2 -translate-y-1/2"
              />
            </div>
            <Button type="submit" variant="primary" className="min-h-jm-touch w-full" disabled={p.busy || !secret}>
              {p.busy ? 'Checking…' : 'Continue'}
            </Button>
            {p.error && <ErrorLine id={`${id}-error`}>{p.error}</ErrorLine>}
          </form>
        )}

        {!operator && p.error && <ErrorLine id={`${id}-error`}>{p.error}</ErrorLine>}

        {offersOperator && (
          <button type="button" onClick={() => go(operator ? 'start' : 'operator')} className={cx(link, 'mt-jm-4 text-jm-caption text-jm-fg-secondary')}>
            {operator ? 'Back to sign in' : 'Operator access'}
          </button>
        )}
      </div>
    </main>
  )
}
