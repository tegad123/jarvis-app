# Desktop layout pass (v1) — 2026-08-30

One breakpoint: `lg` = 1024px (Tailwind's default). Below it the mobile layout
is the one that shipped; the 768–1023 `md` rail is unchanged too.

## What changed (all `lg:`-gated unless marked)
- **Shell** — `TabBar` becomes a 220px full-height rail (asterisk + "Jarvis" at
  the top, 40px icon+label rows, filled accent pill for the active item, tint
  on hover). `main` and the fixed `Chrome` header share one container:
  max-width 1080px, 48px padding, centred in the space right of the rail — so
  "Hi, Dana" and the content have the same left edge.
- **Feed** — hero becomes an 88px strip `TODAY · N updates · All clear.`
  (`HeroCard` renders both shapes; the breakpoint picks). Filter rows are one
  toolbar line each, 12px apart. Cards: 24/20 padding, 14px radius, 16px
  apart, 24px section gaps, hover lift (`.hover-lift` + `shadow-glass`).
  Timeline: a fixed 32px gutter, spine on its centre line, dot centred on the
  headline (`--dot-top`, index.css), spine running dot-to-dot.
- **Sign-in** — one centred column, 360px at most: the heading, one sentence,
  "Continue with Google" at touch height, and "Operator access" as a quiet
  link under it, bottom-centre. Nobody is listed and nothing is typed to sign
  in as a person; that happens on Google's page. "Operator access" swaps the
  Google button for one passphrase field (masked, free-form, with a reveal
  toggle); Continue is disabled until something is typed; "Back to sign in"
  returns. Every step is reachable by Tab and Enter.
- **All sizes** — the sign-in screen and its operator form never scroll
  sideways (checked at 390, 1024 and 1440).
- `prefers-reduced-motion` collapses every transition (index.css, base layer).
- No new colour values: the token audit in `verify.mjs` checks every hex in
  `src/` against `tailwind.config.cjs` (+ the pre-existing chip tints).

## Not shipped
- The `xl` right rail (TODAY card + counter slots from `/api/health/summary`)
  — skipped rather than half-shipped. Follow-up.

## Proof
- `shoot.mjs <base> <tag>` — login / login-operator / feed at 390 and 1440.
- `verify.mjs <base>` — the sign-in screen and its operator form at
  390/1024/1440, keyboard-only sign-in (Tab and Enter to the operator form and
  back, then Enter on "Continue with Google"),
  rail/container/hero/gutter/density/dot/spine geometry at
  1024/1280/1440/1920, no horizontal scroll at each (light + dark), hover
  lift, chevron rotation, dark toggle, md band unchanged at 900, token audit.
- `compare390.mjs <old> <new>` — the pre-change bundle (reconstructed from
  this session's persisted file dumps, built to scratch, served through a
  proxy onto testco's API) vs the new bundle, shot in the same minute: feed,
  feed-with-details, feed-dark **pixel-identical**; shell geometry fingerprint
  identical; the sign-in screen and its operator form are diffed for
  information.
- Each script signs dana in through the app's Google mock
  (`docs/signin_mock.mjs`), so every `<base>` is a sandbox started by
  `docs/tasks/tasks_sandbox.sh` (mock on); the address comes from that
  sandbox's `accounts.db`.
- `node_modules` here is a symlink to hermes-agent's (playwright, pngjs).
