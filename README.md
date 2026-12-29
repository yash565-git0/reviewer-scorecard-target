# LedgerFlow API

**LedgerFlow API** is a multi-tenant Invoice & Wallet Ledger service built with **FastAPI**, **SQLAlchemy 2.0 (async)**, **PostgreSQL 16**, **Alembic**, and **Row-Level Security (RLS)**.

## Architecture Highlights

- **Strict Tenant Isolation**: Every query is scoped by `tenant_id` in the application layer and enforced in PostgreSQL 16 via `FORCE ROW LEVEL SECURITY` using `set_config('app.current_tenant_id', ..., true)` inside each authenticated transaction. The runtime API connects as the non-superuser `app_user` role (`NOBYPASSRLS`).
- **Role-Based Access Control (RBAC)**:
  - `admin`: Approve, pay, void, and refund invoices; deposit, withdraw, and adjust wallets; manage tenant user roles; read and export audit logs.
  - `member`: Create, edit, delete, and submit draft invoices; read tenant invoices, wallets, ledger entries, and summary reports.
  - `auditor`: Strictly read-only access to invoices, wallets, ledger entries, users, summary reports, and audit logs (including CSV/JSON export).
- **Atomic Ledger & Wallet Locking**: Wallet mutations and invoice payouts acquire PostgreSQL row locks (`SELECT ... FOR UPDATE`), run in atomic transactions, enforce `CHECK (balance_cents >= 0)`, and support idempotency keys.
- **Invoice State Machine**: Enforces `draft -> submitted -> approved -> paid` and `draft|submitted|approved -> void`. Paid invoices cannot be voided, deleted, or double-paid. Refunds record an idempotent `refund` ledger entry against paid invoices.
- **Deterministic Pricing & Controls**: Processing fees are calculated with integer basis-point arithmetic based on the tenant plan (`free`: 250 bps, `pro`: 150 bps, `enterprise`: 75 bps). Invoices at or above `$1,000.00` (`APPROVAL_THRESHOLD_CENTS = 100_000`) are flagged for executive review in audit logs.

## Project Structure

```text
.
├── alembic/                  # Async Alembic migrations and RLS policies
├── app/
│   ├── core/                 # Config, constants, exceptions, JWT/bcrypt, dependencies
│   ├── db/                   # Declarative base, ORM models, async session helpers
│   ├── routers/              # FastAPI HTTP routers
│   ├── schemas/              # Pydantic v2 request/response schemas
│   ├── services/             # Business logic services
│   └── main.py               # FastAPI application entrypoint
├── docker/init_db.sql        # Creates non-superuser app_user role
├── scripts/seed.py           # Idempotent sample data loader
├── tests/                    # Async pytest integration test suite
├── docker-compose.yml        # PostgreSQL 16 service and optional API profile
├── Dockerfile
└── pyproject.toml
```

## Quick Start

### 1. Start PostgreSQL 16

```bash
cp .env.example .env
docker compose up -d db
```

### 2. Install Dependencies

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 3. Run Migrations & Load Sample Data

```bash
alembic upgrade head
python -m scripts.seed
```

### 4. Run the API

```bash
uvicorn app.main:app --reload
```

Or run the full stack via Docker Compose:

```bash
docker compose --profile app up --build
```

Interactive OpenAPI documentation is available at `http://localhost:8000/docs`.

## Sample Accounts

All accounts created by `python -m scripts.seed` share the password `Password123!`:

| Tenant | Plan | Email | Role |
| --- | --- | --- | --- |
| Acme Corp | `pro` | `admin@acme.example` | `admin` |
| Acme Corp | `pro` | `member@acme.example` | `member` |
| Acme Corp | `pro` | `auditor@acme.example` | `auditor` |
| Globex Inc | `enterprise` | `admin@globex.example` | `admin` |
| Globex Inc | `enterprise` | `member@globex.example` | `member` |
| Globex Inc | `enterprise` | `auditor@globex.example` | `auditor` |

## API Endpoints

- `GET /health`
- `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me`
- `GET /api/v1/users`, `PATCH /api/v1/users/{user_id}`
- `GET /api/v1/wallets/current`, `POST /api/v1/wallets/deposit`, `POST /api/v1/wallets/withdraw`, `POST /api/v1/wallets/adjust`
- `GET /api/v1/invoices`, `POST /api/v1/invoices`, `POST /api/v1/invoices/bulk-lookup`
- `GET /api/v1/invoices/{invoice_id}`, `PATCH /api/v1/invoices/{invoice_id}`, `DELETE /api/v1/invoices/{invoice_id}`
- `POST /api/v1/invoices/{invoice_id}/submit`, `/approve`, `/pay`, `/void`, `/refund`
- `GET /api/v1/ledger`
- `GET /api/v1/audit-logs`, `GET /api/v1/audit-logs/export`
- `GET /api/v1/reports/summary`

## Testing & Linting

Ensure PostgreSQL is running and migrations are applied, then execute:

```bash
ruff check .
pytest -v
```

## License

MIT License. See [LICENSE](LICENSE).
