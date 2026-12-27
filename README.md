# School Duel City

Django + PostgreSQL platform for school exams, teacher question banks, student attempts, Duel City inter-school leagues, reports, subscriptions and security audit logs.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your PostgreSQL credentials and a strong SECRET_KEY.
python manage.py migrate

# Create the initial platform superuser. The password is read only from the environment.
export DJANGO_SUPERUSER_USERNAME=xalilulloh
export DJANGO_SUPERUSER_PASSWORD='choose-a-strong-password'
python manage.py create_platform_superuser --username xalilulloh

python manage.py runserver 0.0.0.0:8000
```

Open `http://localhost:8000/`. The initial superuser is a staff/superuser with the `superadmin` role. Its password is stored only as a Django password hash; it is not written to source code or `.env.example`.

### PostgreSQL configuration

Set either `DATABASE_URL` or the individual `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` variables. PostgreSQL is the default engine. `DB_ENGINE=sqlite3` is an explicit local-test escape hatch and is not the production configuration.

For a self-contained development database, install the optional development requirements and use the `pgserver` package documented at <https://github.com/orm011/pgserver>. The application itself only requires the normal `psycopg` PostgreSQL driver.

## Main modules

- **accounts**: RBAC roles, admin-created users, CSV/XLSX import, invitation codes, profile editing, password reset, TOTP 2FA, session list and logout-all-devices.
- **schools**: tenant isolation, academic years, classes, subjects, teacher assignments, class promotion, graduate archive and school settings.
- **exams**: per-school question bank, single/multiple/numeric/essay/image questions, draft/review/published/locked workflow, shuffling, attempt limits, timer, automatic submission, local backup and server autosave.
- **duels**: school/class/league formats, Duel City map, attendance penalty, ELO updates, PDF diplomas and appeals.
- **reports**: KPI/trend views, weak-topic analysis, 95% attendance indicator, XLSX and PDF exports.
- **billing**: pilot/base/premium/unlimited tariffs, price multipliers, receipt upload, manual verification and expiry rules.
- **audit**: SHA-256 hash-chained security journal with tamper verification.

## Design

The interface uses a calm light/dark theme with a red primary accent, responsive sidebar, tabular numeric displays and no heavy frontend framework. Every public, application and Django admin page includes the footer **Developed by Xalilulloh**.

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
