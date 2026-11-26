# Architecture

```
Telegram ──► aiogram (polling OR FastAPI webhook, secret-verified)
                │ middlewares: RateLimit → AdminOnly (ADMIN_TELEGRAM_IDS) → handlers
                ▼
        services/ (domain logic, audit log, automation gate)  ──►  PostgreSQL (SQLAlchemy 2 async, Alembic)
                │
                ├─► Redis + Celery workers  (uploads, schedulers, comment polling, weekly plan)  [Phase 2+]
                ├─► Google YouTube Data API v3 (OAuth 2.0, resumable upload, publishAt)           [Phase 2-3]
                ├─► Meta Instagram Graph API (publishing, comments, insights)                      [Phase 5]
                ├─► OpenAI API (metadata, captions, comment classification, replies)              [Phase 2+]
                └─► S3-compatible storage (large videos; Telegram is never the only copy)         [Phase 2]
```

## Safety rules (enforced in code, not just policy)
- Every worker/scheduler MUST call `services.core.automation_allowed()` before acting; the STOP button sets `emergency_stop`.
- Tokens: Fernet-encrypted at rest (`security.encrypt`), log lines pass through `RedactingFilter`, never sent to chat.
- Idempotency: `scheduled_posts.dedupe_key` and `background_tasks.dedupe_key` are UNIQUE; `comments.replied` blocks double replies.
- Always-confirm actions (even in Full mode): deletes, security changes, sensitive/financial/legal posts, unusual replies.
- Product copy is generated ONLY from the `products` table / text you supply; no invented features, prices or testimonials.

## Phases
| # | Scope | Status |
|---|-------|--------|
| 1 | Bot, admin auth, menu, automation modes, STOP, audit log, schema, Docker | **Done and tested** |
| 2 | Google OAuth, large-file intake, resumable YouTube upload, scheduling, retry/resume, editable metadata | **Done and tested** (AI metadata deferred until an OpenAI key exists) |
| 3 | YouTube comments: fetch, classify, suggest, approve, moderate | Not started |
| 4 | Telegram channel posts/polls/schedule | Not started |
| 5 | Instagram publishing + comments (needs Professional account + Meta app review) | Not started |
| 6 | Product DB (/add_product, /promote) | Not started |
| 7 | Content calendar, Monday plan, analytics, reports | Not started |
| 8 | Hardening, deployment guide, full docs | Not started |

## Known platform limits to design around
- YouTube `videos.insert` costs 1,600 quota units (default 10,000/day); unverified API projects upload as private until audited.
- Instagram publishing is limited per 24h and requires a Professional account; Stories/insights availability varies. Unsupported actions will fall back to notify-and-approve.
