# Feature Tracker — DogBoxx

A short public roadmap: what's planned, what's shipped, what was dropped. One line per item.

> **Priority:** P1 must-have · P2 should-have · P3 nice-to-have · P4 someday
> **Effort:** S < 1 hr · M 1–4 hrs · L 4 hrs+
> **Status:** 🔲 todo · 📋 scoped, not started · 🔧 in progress · ✅ done · ❌ dropped

## Open backlog

| # | Priority | Effort | Status | Feature | Summary |
|---|---|---|---|---|---|
| 58 | P3 | M | 📋 | **QuickBooks Online export** | Send monthly invoices to QBO — CSV export first, API push only if needed. |
| 69 | P3 | M | 🔲 | **Build pipeline hardening** | Tighten how the production image is built. |
| 72 | P3 | S | 🔲 | **Handle rate-limited push re-registration** | Back off quietly when push re-subscription is throttled. |
| 82 | P3 | L | 📋 | **One typed invoice calculator** | Every billing page reads its numbers from one calculation instead of re-deriving them. |
| 24 | P3 | L | 🔲 | **Dental cleans service type** | Admin-managed time slots that clients book into. |
| 103 | P4 | M | 🔧 | **Images in newsletters** | The admin can add images to a newsletter from its rich-text editor. Built; goes live once images move to their permanent address. |
| 74 | P4 | S | 🔲 | **Drop `User.notification_preference`** | Remove a column that only ever holds `'email'`. |
| 76 | P4 | L | 📋 | **Accessibility** | Make the calendar, admin lists and assignment board keyboard-usable, label every control for screen readers, and darken the lighter greys. |
| 111 | P3 | M | 🔲 | **Newsletter and broadcast preview** | See the email as clients will, updating as the admin writes (GitHub #185). |
| 112 | P3 | M | 🔲 | **Auto-promote waitlisted bookings** | Confirm waitlisted walks when walker capacity goes up (GitHub #79). |
| 113 | P4 | S | 🔲 | **Leave clients out of one newsletter** | Untick individual recipients for a single send (GitHub #76). |
| 106 | P4 | M | 🔲 | **Look again at Entire (Trails)** | Revisit Entire's Git hosting and Trails review flow once it supports public repos and documents how agent sessions are stored. Try it as a GitHub mirror first. |

## Shipped

### Bookings

| # | Feature | Summary |
|---|---|---|
| 1 | Booking workflow with capacity checks | Capacity = available walkers × per-walker max; waitlist when full; auto-assigns the least-loaded walker. |
| 2 | Recurring bookings (client) | Date range + frequency, expanded server-side; skips weekends and duplicates. |
| 5 | Duplicate-booking prevention | One booking per dog per slot per day, enforced by a database index. |
| 8 | "Book both walks" | Book morning and afternoon in one action. |
| 67 | Long recurring bookings | A series of 50+ bookings asks once before it's sent and shows the count while it's created; client and admin recurring bookings share one booking loop. |
| 75 | Closures wait for in-flight bookings | A booking made at the same moment as a closure is either cancelled by it or refused — never left confirmed on a closed day. Walker-availability changes left as they are (rare overlap at this scale). |
| 29 | Drop-in service | Morning/afternoon drop-in visits with their own board, walker flag and pricing. |
| 78 | Booking lifecycle guards | Stale, repeated or simultaneous actions can't reopen or re-cancel a booking; never-confirmed cancellations aren't billed or warned about. |
| 77 | Transaction integrity | A failed request can't leave partial changes behind. |

### Admin

| # | Feature | Summary |
|---|---|---|
| 3 | Booking board | Calendar + slot view to confirm, cancel and assign; pickup order sequenced automatically. |
| 4 | Dogs view | Searchable dog list; book on an owner's behalf (one-off or recurring). |
| 20 | Client management | Create, view and edit client accounts, with a per-client notification history. |
| 21 | Walker management | Create walkers and manage their schedules and time off. |
| 22 | Admin is also a walker | Admins can walk too, with their own pickup list. |
| 23 | Dashboard | Headline stats, a 4-week booking chart and a walker availability grid. |
| 26 | Invoicing | Monthly per-client invoices with configurable pricing, late-cancel billing and discounts. |
| 27 | Multiple owners per dog | Primary/secondary owners; co-owners can book and view shared dogs. |
| 107 | CSV import retired | The unused bulk CSV client import is removed; clients are added one at a time from the new-client form. |
| 34 | Multi-dog clients | Add further dogs to a client from the client detail page. |
| 35 | Bulk booking operations | Preview-then-cancel a dog's upcoming bookings, filterable by service. |
| 36 | Closures | Close a date or range: cancels bookings (with notices) and blocks new ones. |
| 37 | Daily walker messages | Announcements shown on the walkers' pickup list. |
| 38 | Broadcasts | One-shot bell/email message to everyone booked in a date and slot. |
| 47 | Activity feed | One feed of booking changes and account changes, with bulk actions grouped. |
| 66 | Weekly Overview | Week roster for admins and a weekly tab for walkers. |
| 71 | Safe concurrent walker assignment | Simultaneous assignments can't over-fill a walker. |
| 73 | Slot freeze | Hold new bookings for a date/slot as requests instead of auto-confirming. |
| 79 | Double-slot discount fix | The discount only applies when the dog actually gets both walks. |
| 84 | Phone-friendly walk assignment | Compact dashboard calendar on phones (tap a day twice to assign), a full-screen assign board with Morning/Afternoon lined up across walkers, and a simpler drop-in board. |
| 98 | Admin walk notes + Week view | Admins see and edit a walk's note on the assignment board (shared with the client, shown to walkers); Weekly Overview becomes "Week view", a walker-by-day grid of dog cards with their notes. |
| 100 | Delete a client or dog | The owner can permanently delete a dog, and optionally its owners, or a client with no dogs. Personal details are erased; past walks and invoices stay, labelled "[Deleted dog]" / "[Deleted client]". |
| 95 | Simplify 9 — retire the old assignment page | Removed the unlinked standalone walk board and its unused charts; walks are assigned from the dashboard. |

### Walker

| # | Feature | Summary |
|---|---|---|
| 10 | Pickup list | Daily route with dog photos, addresses and pickup notes, in pickup order. |
| 11 | Schedules | Default weekly schedule, set by the admin. |
| 12 | Unavailability | Date/slot exceptions that reduce capacity automatically. |
| 13 | Self-managed availability | Walkers mark their own time off. |
| 14 | Maps directions | One-tap directions from each pickup card. |
| 15 | Ad hoc available days | Walkers add one-off days outside their usual schedule. |
| 16 | Admin override on allocation | Admin can assign over a walker's unavailability, with a visible warning. |

### Client

| # | Feature | Summary |
|---|---|---|
| 30 | Onboarding | Address, map pin, pickup notes and dog profile on first login. |
| 31 | Profile editing | Address, newsletter preference, dog details and photos. |
| 32 | Monthly walk summary | What was walked and billed each month. |
| 114 | Help guide and privacy page | An illustrated `/help` guide grouped by topic, and a separate `/privacy` policy page. |
| 65 | Rich-text pickup notes | Formatted pickup notes plus a reference photo; formatted broadcasts. |

### Notifications & newsletter

| # | Feature | Summary |
|---|---|---|
| 40 | In-app notifications | Bell with unread count and read state. |
| 41–45 | Booking notifications | Confirmations, requests, cancellations and walker assignments, with an admin audit trail. |
| 46 | Notification overhaul | Status-change audit log and grouped notifications for bulk actions. |
| 48 | Web Push | Push notifications and home-screen badge for the installed app (iOS and Android). |
| 60 | Newsletter | Rich-text newsletter with merge tags and test send. |
| 61 | Email opt-out | One-click unsubscribe link in every newsletter. |
| 85 | Notification bell badge alignment | The unread-count pill sits on the bell's corner in the same place in every browser, client and admin. |
| 96 | Walker daily summaries | One summary of each walker's dogs per slot at 10:00 on the day — walkers' only notification about their walks. |
| 102 | Notification redesign | Fewer, clearer notifications: every owner of a dog gets the same message, nobody is told about their own action, and behind-the-scenes reshuffles stay quiet. |

### Platform & quality

| # | Feature | Summary |
|---|---|---|
| 6 / 55 | Password reset | Emailed single-use reset link. |
| 50 | PostgreSQL | Postgres with Alembic migrations. |
| 51 | Security hardening | CSRF, rate limiting, CSP, secure cookies, safe uploads, session hardening. |
| 52 | Database indexes | Indexes on the hot booking query paths. |
| 53 | Branching model | `develop` for work, `main` for production, PRs between them. |
| 54 | Test suite | Postgres-backed test suite, run in CI. |
| 56 | CI | Migrations from scratch, schema-drift check, tests and dependency audit on every push and PR. |
| 57 | PWA | Installable app with offline shell, pull-to-refresh, per-user page cache, and an automatic reload when returning after an hour away. |
| 59 | July 2026 code review | All findings resolved. |
| 62 | Monitoring | Error tracking and uptime checks via Sentry. |
| 63 | Backup confidence | Tested database restore and upload-backup reconciliation. |
| 101 | Nightly backup inside Railway | The database backup runs as a Railway scheduled job over the private network, with failed or missed runs alerted; the GitHub copy is retired. |
| 99 | Backups pruned by storage rules | Old database backups expire automatically in storage, and recent ones are locked against deletion or overwrite; the nightly job only uploads. Restores can be dry-run first. |
| 105 | Docs site on Zensical | The private handbook builds with Zensical, Material for MkDocs' successor; diagrams keep click-to-zoom. |
| 64 | Session cleanup | Scheduled removal of expired sessions. |
| 68 | Strict script policy | No inline event handlers; CSP blocks them. |
| 70 | Login lockout | Temporary per-account lockout after repeated wrong passwords. |
| 80 | Code tidy-up | Unused variables removed during the client routes split. |
| 81 | Lighter session storage | Login sessions are saved once a day instead of on every request. |
| 97 | Hosting settings as code | Railway service settings (start commands, schedules, healthcheck, volume) live in the repo as Infrastructure as Code, replacing the retired config files. |
| 86 | Simplify 1 — dead code & one-offs | Unused imports, one-off scripts, the old demo seeds and an unneeded package pin removed. |
| 87 | Simplify 2 — capacity & board data | One capacity helper for walks and drop-ins; one board-data builder behind both board endpoints. |
| 88 | Simplify 3 — shared utilities | One email template for newsletters and broadcasts, one dashboard slot-stats helper, simpler link sanitizing and device detection. |
| 89 | Simplify 4 — admin & walker view helpers | One client-detail builder (fixes an error on a rejected add-dog form), one bulk-cancel filter, one photo-replace helper; unused single-entry availability endpoints retired. |
| 90 | Simplify 5 — database error handling | Retired the error-handler module; its two call sites use plain error handling, with tests. |
| 91 | Simplify 6 — front-end helpers | One confirm-modal helper (client home), one card builder and CSS-driven hint bar (board), one alert helper (dogs page). |
| 92 | Simplify 7 — booking request validation | One request path for walk and drop-in bookings (drop-ins now save booking and notifications together); the unused no-JS booking form and a never-firing day limit retired. |
| 94 | Simplify 8 — drop-ins on the dashboard | Drop-ins are assigned from the dashboard's Assign modal (Walks / Drop-ins switch); days with drop-ins to assign show an amber house icon, and the separate drop-in page is retired. |
| 93 | London date everywhere | Every "today" check uses the London date, so pages don't show yesterday's view just after midnight in summer. |
| 104 | London date in the browser | Date pickers and auto-filled end dates use the London date, so recurring end dates aren't a day short in summer. |
| 108 | London date in tests | Tests use the London date like the app, so they can't fail between 23:00 and midnight UTC in summer time; a guard keeps UTC dates out of `tests/`. |
| 109 | Fewer queries on walker pages and booking replies | The walker dog list and pickup list load owner names in one query instead of one per dog; booking and board replies are built before saving, so nothing is re-read afterwards. |

## Dropped

| # | Feature | Reason |
|---|---|---|
| 7 | Capacity display for clients | An "available" indicator is enough. |
| 25 | Standalone invoicing | Superseded by #26. |
| 28 | CSV client/dog import | Shipped, never used; removed by #107. |
| 83 | De-duplicate admin + walker notifications | Covered by #102: walkers no longer get booking notifications, so an admin who walks gets only the admin one. |
| 110 | Python linter in CI | An occasional manual sweep is enough; the first one tidied the existing findings. |
| — | Firebase Auth | Overkill at this scale; Flask-Login is enough. |
| — | Public self-registration | The business creates client accounts itself. |
| — | Walker pickup status tracking | Won't build (owner decision). |

## How to use this file

- **Adding an item:** give it the next free `#`, a priority and effort, and a one-line summary. Put design notes and history in the private handbook, not here.
- **Security-sensitive items:** the row stays neutral (what, not how it could be exploited); the detail goes in the handbook's private backlog.
- **Finishing an item:** move it from the backlog to the right Shipped table.
