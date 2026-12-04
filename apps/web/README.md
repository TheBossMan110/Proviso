# Proviso web

The Proviso frontend: Next.js 16 (App Router), React 19, Tailwind CSS 4, Motion.

```bash
pnpm install
cp .env.example .env.local    # NEXT_PUBLIC_API_URL points at the API (default http://localhost:8000)
pnpm dev                      # http://localhost:3000
pnpm lint && pnpm typecheck && pnpm build
```

| Route | |
|---|---|
| `/` | Landing page: a live proved skill, benchmark numbers, how it works |
| `/signin`, `/auth/callback` | Demo personas and GitHub OAuth |
| `/support` | Customer view: orders, live request timeline over SSE, inbox |
| `/ops` | Operator console: live request feed, path stats, outbox, full traces |
| `/skills`, `/skills/[id]` | Compiled skills, proof certificates, synthesis rounds |
| `/policy` | Change policy parameters and watch every skill re-prove |
| `/playground` | Write a skill and try to get a policy bug past the prover |

Sessions are bearer tokens held in `localStorage`. The API is called directly, so it must list
this site's origin in `PROVISO_WEB_URL` or `PROVISO_CORS_ORIGINS`.
