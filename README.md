# School Duel City

Django platform for school exams, teacher question banks, student attempts, Duel City inter-school leagues, reports, subscriptions and security audit logs. Runs on SQLite 3 locally, PostgreSQL anywhere, and Supabase (PostgreSQL) in production — all keys live in `.env`.

## Quick start (local, SQLite 3)

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # defaults to DATABASE_URL=sqlite:///db.sqlite3
python manage.py migrate

# Create the initial platform superuser (password only from the environment):
export DJANGO_SUPERUSER_USERNAME=xalilulloh
export DJANGO_SUPERUSER_PASSWORD='choose-a-strong-password'
python manage.py create_platform_superuser --username xalilulloh

python manage.py runserver 0.0.0.0:8000
```

Open `http://localhost:8000/`. If `TELEGRAM_BOT_TOKEN` is set in `.env`, the
Telegram bot starts **in the same process** as `runserver` (see below) — no
second terminal needed.

### Database configuration (SQLite / PostgreSQL / Supabase)

Pick one option in `.env` (see `.env.example` for all keys):

- **Local SQLite 3:** `DATABASE_URL=sqlite:///db.sqlite3` (default in the example).
- **Supabase:** paste the pooled connection string from *Supabase → Settings →
  Database → Connection string* into `DATABASE_URL` (or its alias
  `SUPABASE_DB_URL`). Optional API keys: `SUPABASE_URL`, `SUPABASE_ANON_KEY`,
  `SUPABASE_SERVICE_ROLE_KEY`.
- **Any PostgreSQL:** comment out `DATABASE_URL` and set `POSTGRES_HOST`,
  `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
  (or a plain `postgresql://…` `DATABASE_URL`).

### Telegram bot

Set in `.env`: `TELEGRAM_BOT_TOKEN` (from @BotFather),
`TELEGRAM_ADMIN_CHAT_ID`, and the optional role fallbacks
`TELEGRAM_DIRECTOR_CHAT_ID`, `TELEGRAM_TEACHER_CHAT_ID`,
`TELEGRAM_STUDENT_CHAT_ID`. Each user can also store a personal
`telegram_chat_id` in his profile — that always wins.

- Superadmin receives an **hourly platform scan** (totals, growth vs the
  previous period, 14-day chart image).
- Directors receive their school report; teachers their class report
  (chart image); students their newest results.
- Bot commands by role: `/hisobot`, `/sinfim`, `/natija`, `/platforma`, `/help`.
- Manual runs: `python manage.py telegram_scan [--admin-only]` and
  `python manage.py run_telegram_bot`.
- Intervals: `TELEGRAM_ADMIN_SCAN_INTERVAL`, `TELEGRAM_REPORT_INTERVAL`,
  `TELEGRAM_STUDENT_INTERVAL` (seconds, default 3600 = 1 hour).

## Main modules

- **accounts**: RBAC roles (superadmin, director/school_admin, teacher, student, parent, moderator, finance, support), admin-created users with auto-generated passwords shown once on the user card, role editing from the admin panel, profile self-editing, class/subject **change requests** (admin *or* director approval applies the change), CSV/XLSX import, invitation codes, password reset, TOTP 2FA, sessions.
- **schools**: tenant isolation (users of different schools never mix), school list for the superadmin (click a school to open it and add users there), **global subjects catalogue** created by the superadmin that is constant for every school, academic years, classes, teacher assignments (a teacher may have **multiple subjects**; the class assignment is optional and never errors), class promotion, graduate archive.
- **Teacher "Sinfim"**: the teacher sees only his own class(es), adds students manually or imports them from Excel/CSV (auto login/passwords), opens each student and sees every result **question by question — where exactly mistakes were made**, and downloads the class report (XLSX with a chart, PDF with a diagram).
- **Role sidebars**: every role gets its own panel (superadmin: Maktablar/Fanlar/Foydalanuvchilar/Loglar/Moliya; director; teacher: Sinfim; student: Natijalarim; parent; finance; moderator/support). The sidebar scrolls with the mouse at any browser zoom.
- **exams**: per-school question bank (global + own subjects), single/multiple/numeric/essay/image questions, draft/review/published/locked workflow, shuffling, attempt limits, timer, automatic submission, local backup and server autosave.
- **duels**: school/class/league formats, Duel City map, attendance penalty, ELO updates, PDF diplomas and appeals.
- **reports**: KPI/trend views, exam results with per-question analysis, weak-topic analysis, class reports with diagrams, 95% attendance indicator, XLSX and PDF exports; students/parents see only their own results.
- **billing**: pilot/base/premium/unlimited tariffs, price multipliers, receipt upload, manual verification and expiry rules.
- **audit**: SHA-256 hash-chained security journal with tamper verification (visible in the admin panel, filterable by school/action).
- **telegram_bot**: see "Telegram bot" above; auto-starts with `runserver`.

## Design

The interface is a dark-mode SaaS design: pitch-black/obsidian surfaces (`#09090B`–`#11111B`), crimson-red accent (`#EF1D2B`) with a soft red glow on the logo and primary buttons, white display type with a red-highlighted word, muted gray body copy, a translucent pill badge with a red dot, and faint concentric dark-red rings on the hero. A light theme toggle remains available. The sidebar is fully scrollable and reflows at any browser zoom; there is no heavy frontend framework. Every public, application and Django admin page includes the footer **Developed by Xalilulloh**.

## Tests

```bash
python manage.py test
python manage.py check
```

The test suite covers tenant isolation, grading, automatic submission, the 95% rule, audit-chain tamper detection, exports and superuser creation.

## Security notes

- Do not commit `.env`, database files, media uploads or generated static files.
- Use HTTPS and a strong `SECRET_KEY` in production; set `DEBUG=0` and a strict `ALLOWED_HOSTS` list.
- Invitation codes are single-use and expiring. Public registration is not enabled.
- Password reset tokens are hashed, short-lived and single-use. Password changes increment `token_version` and invalidate other sessions.

## Production deployment (Supabase + Vercel)

1. Create a Supabase project ("Schools duels city"). The app connects as a
   dedicated PostgreSQL role through the Supabase pooler (serverless-safe):
   create the role once in the Supabase SQL editor, e.g.

   ```sql
   CREATE ROLE sdc_app LOGIN PASSWORD '<strong-password>';
   GRANT CONNECT ON DATABASE postgres TO sdc_app;
   GRANT USAGE, CREATE ON SCHEMA public TO sdc_app;
   ```

   Supabase's `ensure_rls` event trigger auto-enables row-level security on
   every new public table and breaks Django DDL run as a non-owner role, so
   disable it once from the SQL editor:

   ```sql
   ALTER EVENT TRIGGER ensure_rls DISABLE;
   ```

   Then set on Vercel:
   `DATABASE_URL=postgresql://sdc_app.<project-ref>:<password>@aws-1-<region>.pooler.supabase.com:6543/postgres?sslmode=require`

2. Deploy to Vercel as project **schoolsduelcity** (`api/index.py` WSGI
   entrypoint + `vercel.json`; static files via WhiteNoise after
   `collectstatic`). Required environment variables: `DATABASE_URL`,
   `SECRET_KEY`, `DEBUG=0`, `ALLOWED_HOSTS=*`, `AUTO_MIGRATE=1`
   (migrations run once per cold start), `CRON_SECRET` (cron endpoint),
   and the optional `SUPABASE_URL` / `SUPABASE_ANON_KEY` /
   `SUPABASE_SERVICE_ROLE_KEY` / `TELEGRAM_*` / `TELEGRAM_WEBHOOK_SECRET`.
3. Telegram on Vercel: run
   `python manage.py set_telegram_webhook --url https://schoolsduelcity.vercel.app/telegram/webhook/`
   (the hourly admin scan runs via the `/api/telegram/hourly/` cron
   endpoint — daily on the Vercel Hobby plan, set the schedule to
   `0 * * * *` in `vercel.json` for hourly on Pro; local `runserver`
   keeps the hourly scheduler threads).

Telegram bot (login & role menus): open the bot, press /start, then enter
your platform login and password — the bot links your Telegram chat to the
account and shows a menu for your role (superadmin: platform scan + bot
settings, director: school report, teacher: class report, student: my
results, parent: children results; /logout unlinks). Superadmins can tune
the automatic platform scan from the bot settings menu (on/off and interval
30 min – 24 h; scans are sent with a chart to every linked superadmin).
On Vercel the webhook is registered via
`GET /api/telegram/setup-webhook/?secret=<CRON_SECRET>`; hourly delivery
needs a pinger on that schedule (Vercel Pro cron, or a free cron-job.org
job calling `/api/telegram/hourly/` with the `CRON_SECRET` bearer header —
the endpoint itself enforces the configured interval).

Excel import notes: directors import users at `/users/import/` (ready
logins/passwords are honoured, downloaded template available), teachers
import students of their class at `/sinfim/` — one bad row never blocks
the rest. Superadmin can permanently delete schools, users, classes,
exams, seasons, duels and nizom (appeals) from the UI.

## Stage 4: platform texts, question bank PDF, monthly cleanup

- **Announcement popup**: superadmin writes it at `/platform-texts/` (sidebar
  “Platforma matnlari”); every logged-in user sees a small modal with the text
  and an **OK** button (once per version).
- **Platform terms**: shown automatically when entering the site (must accept);
  on the login screen “📜 Platforma shartlari” / “🔒 Maxfiylik siyosati” open
  the same modal. Texts are editable by the superadmin on `/platform-texts/`.
- **Question bank PDF**: any staff member downloads **all** questions (with
  options + answer key) as one PDF with one button — `/exams/bank.pdf/`
  (add `?older=1` for only expiring exams) or per-exam `…/questions.pdf/`.
- **Monthly cleanup**: finished exams older than 30 days are reminded to the
  superadmin, school directors and teachers (Telegram bot + site banner),
  the PDF link is included, then the exams are deleted (`POST /exams/cleanup/`,
  superadmin only; `/tozalash` in the bot; automatic from the cron tick).
- Bot extras: `/imtihonlar`, `/savollar`, `/tozalash` (+ menu buttons).

## Stage 5: pre-delete backup to Telegram channels/groups

Before the monthly deletion, a **full-platform backup** (every exam, question
and result — PDF + XLSX) is sent by the bot to every configured backup
channel/group where the bot is admin:

- Superadmin manages targets **from the bot**: ⚙️ Sozlamalar → 📦 Zaxira
  kanallari → ➕ (send `@username` or chat ID), or `/zaxira_add @kanal`,
  `/zaxira` lists them, 🗑 removes.
- **Safety gate:** while `require_backup` is on (default, toggleable in bot
  settings), if no channel is configured or sending fails (internet/Telegram
  problem), the deletion is **aborted — nothing is deleted** — and a report
  is sent to the superadmin's personal bot chat. After a successful backup
  the usual reminders go out and old exams are deleted; the superadmin also
  gets a success report.

## Stage 6: cleanup deletes questions + junk logs only (results kept)

The monthly cleanup no longer deletes whole exams. For exams older than
30 days it deletes **only their questions** (options/per-question answers
cascade) plus junk logs — exam events older than 30 days, audit-log
entries older than 30 days (hash chain re-anchored so verification still
passes), stale telegram steps and expired sessions. **Exam rows, attempts,
scores and percentages stay forever.** The pre-delete backup (PDF + XLSX,
including a "Loglar" sheet with the audit entries being pruned) is still
sent to the configured Telegram channels/groups first, and the safety
gate (abort + report to superadmin) is unchanged.

## Stage 7: points, duels 1v1, announcements bell, awards, Top Users

**Platform points** (`User.points` + `PointsEvent` ledger): exam correct
answer +2, duel answer +10, duel win +30, teacher-test correct +5, award
bonus points. Presence middleware stamps `last_seen_at` (throttled) so
online/offline dots are real.

**Announcement bell** (top-right, all roles): red numeric badge with the
unread count; superadmin publishes from the announcements page (optionally
broadcast to all linked Telegram users). Opening the page marks all read.

**1v1 duels**: students/teachers pick subject → class → student (with
online status). Online opponents get an iPhone-style floating toast with
✅ Accept / ❌ Decline / 🕐 Later (1–24h, then Send). Accept starts a duel
with the same 10 random bank questions for both players; finishing both
scores the match, awards the winner +30 and per-answer points. Declines
and schedules notify the challenger via the same toast polling (`/api/duels/incoming/`).

**Top Users** page (sidebar, all roles): everyone ranked by points, search
by name/username/school, separate student/teacher rating tabs. Tapping a
user opens a public profile (strongest subjects, awards, recent results).
Top-3/TOP-10 rating emojis are admin-editable (`RatingEmojiSettings`).

**Teacher test section**: teachers take random 10-question tests from the
bank by subject. **Attendance journal** for teachers/admins.
**Weak topics** panel on “Sinfim” (questions with <70% accuracy).

**Admin Awards**: superadmin-only sidebar item — create emoji badges,
assign them to users (points bonus), edit rating emojis; clicking a badge
opens the recipients page. Badges render on profiles, Top Users and taps.

**Extras from the roadmap**: Excel question import into existing exams
(+ downloadable template), automatic test generator from the bank,
exam access codes (6-char) with join-by-code, certificates (PDF with QR
verification, issued at ≥80%), bot exam reminders + subscription-expiry
warnings + weekly parent digest + weekly TOP-10 post (all on the hourly
cron, deduped), manual backup button + system health page
(`/system-health/`, superadmin).

All migrations are additive — existing users/data are untouched.

## Stage 8: tariff-based feature gating (Pilot Free / Baza / Premium / Unlimited)

Non-superadmin functionality is now unlocked per school tariff
(`School.tariff`, kept in sync with the latest `Subscription`; the tariff is
chosen when the school is created/edited and via billing). Cumulative:

- **Pilot Free** — basic daily use only: auth/profile/theme, certificate
  verification, school settings, classes/subjects, manual user creation,
  manual exams + taking tests, attendance, class roster, basic results.
  Closed: 2FA & sessions, Excel import, Telegram bot, 1v1 duels, Duel
  City, awards/emoji layer, appeals, announcements, Top Users.
- **Baza** — + invitations, announcements (bell + badge), Top Users with
  profiles/search, Telegram bot (results/reports/reminders), Excel import
  (exams/users/class), enrollments & parent↔student links, change-request
  review, XLSX/PDF exports, teacher class reports, weak-topics panel,
  teacher test section, student/teacher ratings, absence excuses, detailed
  per-question analysis, parent exam list + weekly bot digest, school logs.
- **Premium** — + 2FA and session management, academic-year operations
  (year create, class promotion, graduate archiving), auto-test generator,
  question-bank PDFs, certificates (≥80%), Duel City (create/view/diploma/
  appeals), 1v1 duels with floating toasts, join-by-code; moderators can
  record duel results and review appeals for premium schools.
- **Unlimited** — everything above plus the awards/emoji layer (rating
  emojis and award badges become visible) and unlimited slots/exports.

Enforcement: a central registry in `apps/billing/features.py`
(`FEATURE_MIN_LEVEL`), a `@feature_required` decorator on views, tariff-aware
sidebar/topbar (context processor exposes `plan_features`), bot sends gated
in `notify_user`, and school-scoped checks for staff moderation actions.
Superadmin always passes. Legacy schools without any Subscription fall back
to **Baza** so existing users keep daily features. No schema changes were
needed (`School.tariff` and subscription plans already existed); creating or
editing a school now also syncs a matching Subscription row.

Tests: 158 OK (17 new tariff tests in `apps/billing/tests_tariffs.py`).
