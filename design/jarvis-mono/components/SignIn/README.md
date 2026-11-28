# SignIn

The web sign-in screen: Continue with Google, and operator access tucked away at the bottom for support. There is no PIN. On the iPhone, people can also sign in with Apple; that button lives in the app, not here.

**Provide**
- `google`: whether this team signs in with Google. From `/api/auth/methods`.
- `apple`: whether this team offers Sign in with Apple in the iPhone app. Only changes the sentence shown when Google is off.
- `operatorAccess`: whether the operator passphrase is accepted where this page was opened. From `/api/auth/methods` (`passphrase`).
- `onGoogle`: go to the Google sign-in.
- `onSubmit({ secret })`: sign in with the operator passphrase.
- `busy`, while the request is in flight. The button reads "Checking…".
- `error`, the sentence to show:
  - "That passphrase didn’t work."
  - "Too many attempts. Wait a few minutes and try again."
  - "Something went wrong. Try again."
- Optional: `onModeChange(mode)` (use it to clear `error`), `defaultMode` (`start` | `operator`), `defaultSecret`, `brand`.

**Behaviour**
- The screen draws only what the server offers. With Google off it shows no button and one sentence: "This team signs in with Apple, in the Jarvis iPhone app." or "Nobody can sign in at this address."
- With Google off and operator access on, that sentence is shown with the "Operator access" link under it.
- One primary at a time: Continue with Google on the start screen, Continue on the operator form.
- The passphrase field is a large pill with a show/hide eye. The error is shown beside the red alert icon; the caller clears the field by remounting the screen, as `screens/Login.tsx` does.
- "Operator access" is a quiet grey link at the bottom, on purpose. It is for support and recovery, and offering it first would teach people to share one secret.

**Files.** `SignIn.tsx` is the component (React 18, Tailwind 3 with `tailwind/preset.cjs`). `preview.html` shows it in a few states: open it in a browser, or see every preview in `previews/index.html`.
