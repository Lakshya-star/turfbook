# TurfBook — Sports Slot Booking with Payments

**Live Demo:** https://turfbook-oi99.onrender.com  
**API Docs (Swagger):** https://turfbook-oi99.onrender.com/docs

TurfBook is a full-stack sports turf and court slot booking web application built with **FastAPI**, **PostgreSQL**, **SQLAlchemy**, **Alembic**, **APScheduler**, and **Cashfree Payments (Sandbox/Test Mode)**.

Its core engineering focus is **concurrency-safe slot booking**: even if multiple users click **Book** on the same slot at the exact same millisecond, PostgreSQL row-level locking (`SELECT ... FOR UPDATE`) and a partial unique index guarantee that at most one user wins the hold.

> **Sandbox Notice:** All online payments and refunds run in **Cashfree Payments SANDBOX/TEST mode**. Do not use production credentials.

---

## Features

- **JWT Auth & Role-Based Access:** Registration (`role` forced to `user`), login, bcrypt password hashing, `/auth/me`, and `admin`-only protection.
- **Venue & Slot Management (Admin):** Create, edit, and soft-deactivate venues (`is_active`), and generate hourly slots over a date range with automatic duplicate skipping.
- **Dynamic Peak Pricing:** Base hourly rate during normal hours, **`+30%`** during weekday evenings (**6 PM – 10 PM**) and **all weekend hours** (Saturday & Sunday), configured in `app/config.py` and `app/services/pricing_service.py`.
- **Concurrency-Safe 10-Minute Holds:** `POST /bookings/hold` locks rows with `SELECT ... FOR UPDATE`, enforces a max of **2 active holds per user**, and returns `409 Conflict` to losing requests.
- **Automatic Hold Expiry:** In-process **APScheduler** job runs every minute (`FOR UPDATE SKIP LOCKED`) to release unpaid holds, paired with lazy expiry checks when reading slots or bookings.
- **Cashfree Sandbox Checkout & Webhooks:** Create orders (`POST /payments/create-order`), verify idempotently (`POST /payments/verify`), verify HMAC-SHA256 webhook signatures (`POST /payments/webhook`), and automatically refund if payment completes after a hold has already expired.
- **Tiered Cancellations & Refunds:** Cancelling a paid booking triggers a Cashfree refund based on time remaining before the slot (`>24h: 100%`, `2–24h: 50%`, `<2h: 0%`) and immediately releases the slot for re-booking.
- **Admin Dashboard & CSV Export:** Bookings per venue, daily revenue Chart.js line chart, cancellation counts, and formula-safe CSV export (`GET /admin/bookings/export`).
- **Frontend UI:** Plain HTML, CSS, and JavaScript (`fetch` API) served directly by FastAPI with a live hold countdown timer and Cashfree Checkout JS v3 modal.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic |
| Database | PostgreSQL |
| Auth | PyJWT, Passlib + bcrypt |
| Payments | Cashfree Payment Gateway (`cashfree-pg` Python SDK & Cashfree JS v3, **Sandbox Mode**) |
| Background Jobs | APScheduler (`BackgroundScheduler`) |
| Frontend | HTML5, CSS3, Vanilla JavaScript (`fetch`), Chart.js |
| Tests | pytest, httpx |
| Deployment | Render (Web Service + Managed PostgreSQL via `render.yaml`) |

---

## Architecture Diagram

```mermaid
flowchart LR
    Browser["Browser (HTML/CSS/JS + Chart.js + Cashfree JS v3)"] -->|"REST API + JWT"| FastAPI["FastAPI App (Uvicorn)"]
    FastAPI -->|"SQLAlchemy + SELECT FOR UPDATE"| Postgres[("PostgreSQL (turfbook)")]
    FastAPI -->|"Every 1 min: SKIP LOCKED expiry"| Scheduler["APScheduler (In-Process)"]
    Scheduler --> Postgres
    FastAPI -->|"Sandbox Orders, Verify, Refunds"| Cashfree["Cashfree PG Sandbox API"]
    Cashfree -->|"HMAC-SHA256 Webhook"| FastAPI
```

---

## Database Schema

```mermaid
erDiagram
    users ||--o{ bookings : "makes"
    venues ||--o{ slots : "has"
    slots ||--o{ bookings : "reserved by"
    bookings ||--o{ payments : "paid via"
    payments ||--o{ refunds : "refunded via"

    users {
        int id PK
        varchar name
        varchar email UK
        varchar password_hash
        varchar role "user | admin"
        timestamptz created_at
    }
    venues {
        int id PK
        varchar name
        varchar sport
        varchar city
        text address
        numeric base_price
        time open_time
        time close_time
        boolean is_active
        timestamptz created_at
    }
    slots {
        int id PK
        int venue_id FK
        timestamptz start_time
        timestamptz end_time
        numeric price
        varchar status "available | held | booked"
    }
    bookings {
        int id PK
        int user_id FK
        int slot_id FK
        varchar booking_code UK
        numeric amount
        varchar status "held | paid | expired | cancelled"
        timestamptz hold_expires_at
        timestamptz created_at
    }
    payments {
        int id PK
        int booking_id FK
        varchar gateway_order_id UK
        varchar gateway_payment_id UK
        numeric amount
        varchar status "created | paid | failed"
        timestamptz created_at
    }
    refunds {
        int id PK
        int payment_id FK
        numeric amount
        varchar status "pending | processed | failed"
        varchar reason
        timestamptz created_at
    }
```

Key database constraints:
- `UNIQUE (venue_id, start_time)` on `slots` prevents generating duplicate hourly slots.
- **Partial Unique Index** `uq_bookings_one_active_per_slot` on `bookings(slot_id) WHERE status IN ('held', 'paid')` guarantees at the database level that a slot has at most one active booking while allowing cancelled/expired slots to be re-booked.

---

## How Double-Booking Prevention Works

1. **Row-Level Locking (`SELECT ... FOR UPDATE`):** When `POST /bookings/hold` runs, PostgreSQL locks the `users` row first (to enforce the max-2-holds limit concurrently) and then locks the target `slots` row in a fixed `users -> slots` order (preventing deadlocks).
2. **Serialized Decision:** If two users click at the exact same millisecond, Request A holds the slot lock, creates the `held` booking (`hold_expires_at = now + 10 min`), sets `slot.status = 'held'`, and commits. Request B waits a few milliseconds at the lock, then reads `slot.status == 'held'` and receives `409 Conflict`.
3. **Database Safety Net:** The partial unique index `uq_bookings_one_active_per_slot` ensures PostgreSQL itself rejects any duplicate active booking on the same `slot_id`.
4. **Expiry-on-Read + Background Sweeper:** APScheduler releases overdue holds every minute (`FOR UPDATE SKIP LOCKED`), and slot/booking reads also flush overdue holds immediately so a late background tick never causes stale results.

---

## Refund Policy

Configured in `app/config.py` and `.env`:

| Time Before Slot `start_time` | Refund Percentage |
|---|---|
| More than 24 hours (`> 24h`) | **100%** |
| Between 2 and 24 hours (`2h – 24h`) | **50%** |
| Less than 2 hours (`< 2h`) | **0%** |

- Cancelling a paid booking initiates a Cashfree refund with a deterministic `refund_id`, stores a record in `refunds`, sets the booking to `cancelled`, and returns the slot to `available`.
- If a payment succeeds at Cashfree **after** the 10-minute hold already expired, TurfBook records the payment, leaves the booking `expired` (releasing the slot if still held), and triggers an automatic 100% refund.

---

## Local Setup

1. **Create PostgreSQL databases:**
   ```bash
   createdb turfbook
   createdb turfbook_test
   ```
2. **Create a Python 3.11+ virtual environment & install dependencies:**
   ```bash
   python3.11 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Edit .env with your local DATABASE_URL, JWT_SECRET_KEY, and Cashfree SANDBOX keys
   ```
4. **Run Alembic migrations:**
   ```bash
   .venv/bin/alembic upgrade head
   ```
5. **Create an admin user:**
   ```bash
   .venv/bin/python -m app.utils.seed_admin --name "Admin" --email "admin@turfbook.com" --password "AdminPassword123"
   ```
6. **Start the server:**
   ```bash
   .venv/bin/uvicorn app.main:app --reload
   ```
   - Web app: `http://127.0.0.1:8000/`
   - Swagger UI: `http://127.0.0.1:8000/docs`

7. **Run the pytest suite (real PostgreSQL + mocked Cashfree):**
   ```bash
   .venv/bin/pytest -v
   ```

---

## Environment Variables

| Variable | Description | Example |
|---|---|---|
| `DATABASE_URL` | PostgreSQL connection URL | `postgresql+psycopg2://user@localhost:5432/turfbook` |
| `JWT_SECRET_KEY` | Secret for signing JWTs (32+ chars) | `openssl rand -hex 32` |
| `JWT_ALGORITHM` | JWT signing algorithm | `HS256` |
| `JWT_EXPIRE_MINUTES` | Access token TTL in minutes | `60` |
| `APP_TIMEZONE` | Venue timezone for slots & peak pricing | `Asia/Kolkata` |
| `PEAK_PRICE_MULTIPLIER` | Multiplier for peak slots | `1.30` |
| `HOLD_DURATION_MINUTES` | Minutes a slot hold remains active | `10` |
| `MAX_ACTIVE_HOLDS_PER_USER` | Max concurrent holds per user | `2` |
| `CASHFREE_ENV` | Must be `SANDBOX` | `SANDBOX` |
| `CASHFREE_APP_ID` | Cashfree Sandbox Client ID | `TEST...` |
| `CASHFREE_SECRET_KEY` | Cashfree Sandbox Secret Key | `cfsk_ma_test_...` |
| `CASHFREE_WEBHOOK_SECRET` | Cashfree webhook secret (Sandbox Client Secret) | `cfsk_ma_test_...` |
| `FRONTEND_BASE_URL` | Base URL for Cashfree `return_url` | `http://127.0.0.1:8000` |

---

## API Endpoints

| Group | Method & Path | Auth | Description |
|---|---|---|---|
| Health | `GET /health` | Public | API & PostgreSQL connectivity check |
| Auth | `POST /auth/register` | Public | Register a `user` account |
| Auth | `POST /auth/login` | Public | Login and receive JWT |
| Auth | `GET /auth/me` | User | Get current authenticated user |
| Venues | `GET /venues` | Public | List active venues (`sport`, `city` filters) |
| Venues | `GET /venues/{venue_id}` | Public | Get single active venue |
| Venues | `POST /venues` | Admin | Create a venue |
| Venues | `PATCH /venues/{venue_id}` | Admin | Update venue fields |
| Venues | `PATCH /venues/{venue_id}/deactivate` | Admin | Soft-deactivate venue |
| Slots | `POST /venues/{venue_id}/slots/generate` | Admin | Generate hourly slots for date range |
| Slots | `GET /venues/{venue_id}/slots` | Public | List slots for a `date` |
| Bookings | `POST /bookings/hold` | User | Hold a slot (`SELECT FOR UPDATE`) |
| Bookings | `GET /bookings/my` | User | List current user's bookings |
| Bookings | `GET /bookings/{booking_code}` | Owner/Admin | View booking details & code |
| Bookings | `POST /bookings/{booking_code}/cancel` | Owner/Admin | Cancel booking & trigger refund |
| Payments | `POST /payments/create-order` | User | Create Cashfree Sandbox order |
| Payments | `POST /payments/verify` | Owner/Admin | Idempotently verify Cashfree payment |
| Payments | `POST /payments/webhook` | Cashfree HMAC | Process Cashfree payment webhooks |
| Admin | `GET /admin/dashboard` | Admin | KPIs, venue stats, daily revenue series |
| Admin | `GET /admin/venues` | Admin | List all venues (including inactive) |
| Admin | `GET /admin/bookings/export` | Admin | Download bookings CSV for date range |

---

## Postman Collection

Import [`TurfBook.postman_collection.json`](TurfBook.postman_collection.json) into Postman Desktop to test all endpoints with pre-configured variables (`base_url`, `user_token`, `admin_token`, `booking_code`, `order_id`).

---

## Deployment on Render

1. Push this repository to GitHub (make sure `.env` is NOT committed).
2. In Render, click **New -> Blueprint** and select your repository (`render.yaml` provisions both the Python Web Service and Managed PostgreSQL).
3. Fill in the `sync: false` environment variables in Render (`CASHFREE_APP_ID`, `CASHFREE_SECRET_KEY`, `CASHFREE_WEBHOOK_SECRET`, and `FRONTEND_BASE_URL` = your `https://<app>.onrender.com` URL).
4. Once deployed, open the Render **Shell** tab once to create your admin user:
   ```bash
   python -m app.utils.seed_admin --name "Admin" --email "admin@turfbook.com" --password "YourStrongPassword"
   ```
5. *(Optional)* Add `https://<your-app>.onrender.com/payments/webhook` in the Cashfree Sandbox Dashboard -> Webhooks.

---

## Screenshots

### Venue Browse & Filters
![Venue Browse](docs/screenshots/venues.png)

### Hourly Slot Picker (with +30% Peak Badges)
![Slot Picker](docs/screenshots/slots.png)

### Checkout with 10-Minute Hold Countdown Timer
![Checkout Countdown](docs/screenshots/checkout.png)

### Admin Dashboard (Chart.js Revenue Graph & CSV Export)
![Admin Dashboard](docs/screenshots/admin.png)
