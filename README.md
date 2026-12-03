# Mini Pharmacy Management Backend

Multi-branch pharmacy backend built with **Django 5 + Django REST Framework + PostgreSQL**.
It focuses on data integrity, transactional billing, concurrency safety and role/branch access control.
A small web app for the counter and the stockroom ships with it (see [Web app](#web-app)).

## Key design decisions

| Topic | Decision |
|---|---|
| **Inventory model** | Stock lives in **branch-specific `InventoryBatch` rows** (batch number, expiry, quantity, cost). A `Medicine` is a global catalogue entry with **no quantity or expiry of its own**. The "quantity" and "expiry date" a medicine needs are exposed as read-only **annotated** fields on the medicines API: `total_quantity` (sum of sellable stock across the caller's authorised branches) and `nearest_expiry` (earliest expiry among that sellable stock). *Sellable* = `quantity > 0` and not expired. |
| **FEFO** | Sales draw from the batch that expires first, then the next, spanning batches when needed. Expired and empty batches are never sold from. A batch expiring *today* is still sellable. |
| **Stock ledger** | `StockMovement` is an append-only ledger (`PURCHASE`, `ADJUSTMENT`, `SALE`, `VOID_RETURN`) with `quantity_before/after`. Every quantity change writes one row in the same transaction. It is immutable at three layers: the ORM (`save`/`delete`/bulk ops raise), the API (read-only) and a **PostgreSQL trigger** that rejects `UPDATE`/`DELETE`. Batch `quantity` cannot be edited via `PATCH`, only through `adjust` or a sale/void. |
| **Locking** | `create_invoice` locks the affected batches with `SELECT ... FOR UPDATE` in one global order `(medicine_id, expiry_date, id)`, so two sales (or a sale and a void) can never deadlock. The invoice counter row is locked last. Under READ COMMITTED, PostgreSQL re-checks `quantity > 0` on rows another transaction changed while we waited, so allocation always uses fresh data. |
| **Atomicity** | The whole sale (invoice, items, allocations, stock decrements, ledger rows, invoice number) is one transaction. If any line is short, `InsufficientStockError` (409) rolls everything back, including the invoice number, so numbers stay gap-free. |
| **Invoice numbers** | `{BRANCH_CODE}-{YYYYMMDD}-{seq}` from a per-branch, per-day **counter row** created with `ON CONFLICT DO NOTHING` and incremented under `FOR UPDATE`. Never `count() + 1`. |
| **Idempotency** | `Idempotency-Key` header. The DB constraint `UNIQUE(created_by, idempotency_key)` is the guard. A transaction-scoped **advisory lock** on `(user, key)` serialises racing duplicates so the loser *replays* the winner's invoice (200) instead of failing with a spurious "insufficient stock". A stored request fingerprint means the same key with a *different* body returns `409 idempotency_conflict`. |
| **Void** | Locks the invoice, restores stock to the **exact batches** recorded in `InvoiceItemAllocation`, writes `VOID_RETURN` rows, all atomically. A second void is rejected (`409 invoice_already_void`); partial unique indexes on the ledger make a double deduction or double restore impossible even if application code had a bug. |
| **Money** | `Decimal` only (`DecimalField(12, 2)`), computed server-side with `ROUND_HALF_UP`. Client-sent totals are ignored. DB `CHECK`s enforce `total = subtotal - discount + tax`, `line_total = unit_price * quantity` and non-negative amounts. |
| **Access control** | DRF permission classes decide whether a *role* may attempt an action (403). **`get_queryset()` scoping** decides which *objects* exist for the caller, so out-of-scope rows return **404**, never 403, and existence is not leaked. A branch id in a request body is validated against the caller's writable branches, never trusted. |
| **Layering** | Thin views, validation-only serializers, business rules in `services.py` per app. |

## Tech stack

Python 3.11+, Django 5.2, DRF, PostgreSQL 16 (no SQLite, including tests), `djangorestframework-simplejwt` (with refresh-token blacklist), `drf-spectacular`, `django-filter`, `django-environ`, `psycopg[binary]`, `pytest` + `pytest-django` + `pytest-cov` + `factory_boy`, `ruff`.

## Prerequisites

* Python 3.11+
* PostgreSQL 14+ (or Docker, using the bundled `docker-compose.yml`)

## Setup

**Quickest: everything in Docker.** `docker compose up --build`, then open http://localhost:8000/app/ (demo data is seeded; accounts are listed below). This is a development setup. The manual steps follow for running Django on your machine.

```bash
# 1. virtualenv + dependencies
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. database: either use Docker ...
docker compose up -d db
#    ... or create it yourself. The role needs CREATEDB so pytest can create test_pharmacy:
#    psql -U postgres -c "CREATE USER pharmacy WITH PASSWORD 'pharmacy' CREATEDB;"
#    psql -U postgres -c "CREATE DATABASE pharmacy OWNER pharmacy;"

# 3. environment
cp .env.example .env          # then edit SECRET_KEY etc.

# 4. schema + data
python manage.py migrate
python manage.py createsuperuser     # a Super Admin: you must also set role=SUPER_ADMIN (see note)
python manage.py seed_demo_data      # optional: 2 branches, one user per role, medicines, batches

# 5. run
python manage.py runserver
```

> `createsuperuser` sets the role to `SUPER_ADMIN` automatically (custom manager). `seed_demo_data` is idempotent and creates users `superadmin`, `admin_ktm`, `admin_pkr`, `staff_ktm`, `staff_pkr`, all with password `Demo-pass-123` (**demo only**).

### Demo data

`seed_demo_data` (run automatically by `docker compose up`) creates the following. It is idempotent: running it again adds nothing twice.

**Accounts** (password for all: `Demo-pass-123`, demo only)

| Username | Role | Branch |
|---|---|---|
| `superadmin` | Super admin | all branches |
| `admin_ktm` | Branch admin | KTM |
| `admin_pkr` | Branch admin | PKR |
| `staff_ktm` | Staff | KTM |
| `staff_pkr` | Staff | PKR |

**Branches:** `KTM` Kathmandu Central, `PKR` Pokhara Lakeside.

**Medicines** (7, in 4 categories)

| SKU | Name | Category | Price |
|---|---|---|---|
| `PARA-500` | Paracetamol 500mg | Analgesics | 3.50 |
| `IBU-400` | Ibuprofen 400mg | Analgesics | 5.25 |
| `AMX-500` | Amoxicillin 500mg | Antibiotics | 12.00 |
| `AZI-250` | Azithromycin 250mg | Antibiotics | 18.75 |
| `VITC-1000` | Vitamin C 1000mg | Vitamins | 8.40 |
| `VITD-60K` | Vitamin D3 60000 IU | Vitamins | 22.10 |
| `OMEP-20` | Omeprazole 20mg | Antacids | 6.90 |

**Stock:** the same 9 batches in each branch (18 in total), named like `PARA-500-KTM-A`, each received through the normal service so it has a ledger entry. Cost is 60% of price. Expiry is counted from the day you seed.

| SKU | Batch | Expires in | Quantity | Good for trying |
|---|---|---|---|---|
| `PARA-500` | A / B | 20 / 240 days | 40 / 200 | oldest-expiry-first selling across two batches |
| `IBU-400` | A | 300 days | 120 | |
| `AMX-500` | A / B | 25 / 180 days | 8 / 30 | near-expiry batch, and a sale larger than batch A |
| `AZI-250` | A | 365 days | 60 | |
| `VITC-1000` | A | 400 days | 90 | |
| `VITD-60K` | A | 12 days | 6 | expiring soon and low stock |
| `OMEP-20` | A | 150 days | 75 | |

No invoices are seeded, and no expired stock either (the API refuses to receive it).

### Environment variables

| Variable | Description | Default |
|---|---|---|
| `SECRET_KEY` | Django secret key (required) | none |
| `DEBUG` | Debug mode | `False` |
| `ALLOWED_HOSTS` | Comma-separated hosts | `localhost,127.0.0.1` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD` | PostgreSQL credentials (required) | none |
| `DB_HOST`, `DB_PORT` | PostgreSQL host/port | `localhost`, `5432` |
| `JWT_ACCESS_MINUTES` | Access token lifetime | `30` |
| `JWT_REFRESH_DAYS` | Refresh token lifetime | `7` |

## Tests, lint, coverage

```bash
pytest                                                   # all tests, real PostgreSQL
pytest --cov=apps --cov-report=term-missing              # with coverage
pytest tests/test_concurrency.py -v                      # the threaded race tests
ruff check .
python manage.py makemigrations --check --dry-run        # migrations match the models
```

The suite creates and destroys `test_<DB_NAME>` on the same server. Concurrency tests use `@pytest.mark.django_db(transaction=True)` with real threads, each on its own connection.

## Web app

After `python manage.py runserver`, open **http://localhost:8000/app/** (the site root redirects there). Sign in with one of the seeded accounts, for example `staff_ktm` / `Demo-pass-123`.

| Screen | Who | What it does |
|---|---|---|
| **Sell** | everyone | Find a medicine, build the invoice on the "label", complete the sale. Shows which batch each unit came from. |
| **Invoices** | everyone (staff see their own) | Browse, search and filter; open one to see its batch allocations. Admins can void it. |
| **Stock** | everyone read, admins write | Batches ordered by expiry, receive deliveries, adjust counts, and the ledger of every movement. |
| **Medicines** | everyone read, admins write | Catalogue with live quantity and nearest expiry; add, edit, deactivate; manage categories. |
| **People** | admins | Accounts for your branches. Super admins also manage branches. |

What to know before changing it:

* **No build step.** Plain HTML, CSS and ES modules in `frontend/`, no CDN, fonts bundled (Fira Sans and Bitter, SIL OFL; licences are in `frontend/fonts/`). Django serves the folder at `/app/` (`apps/core/frontend.py`), so the browser and the API share an origin and there is no CORS setup. For heavy traffic, put the same folder behind nginx or a CDN.
* **The UI only offers what the API allows; the API is still the authority.** Hiding "Receive stock" from staff is a convenience. Every rule is enforced server-side and the UI shows the API's error message when it refuses.
* **Sales are safe to retry.** Each sale carries an `Idempotency-Key`. If the connection drops after the server recorded the sale, pressing *Complete sale* again replays the same key and the screen reports "Already recorded" instead of selling twice.
* **Money is integer cents** in the browser, so the totals preview never differs from the server's decimal arithmetic.
* **Tokens live in `sessionStorage`**, so closing the tab signs the user out. A 401 triggers one shared refresh and one retry; if the refresh token is rejected the user returns to the sign-in screen with an explanation.
* **Content-Security-Policy** is sent with every file: same-origin only, no inline scripts.
* Set `SHOW_DEMO_HINT = false` in `frontend/js/config.js` to hide the seeded-account hint on the sign-in screen (do this outside demos). `LOW_STOCK` in the same file must match the API's low-stock threshold of 10.
* There is no dark theme.

`tests/test_frontend.py` checks that the app is served with its security headers, that every page and font it references exists, and that every API path the JavaScript calls resolves to a real route.

## API docs

* Swagger UI: `/api/docs/`  ·  ReDoc: `/api/redoc/`  ·  OpenAPI schema: `/api/schema/`
* Authorize in Swagger UI with `Bearer <access token>`.
* All endpoints are under `/api/v1/`; lists are paginated (`?page`, `?page_size` up to 100) and support `?search=` and `?ordering=`.

### Endpoints

| Area | Endpoints |
|---|---|
| Auth | `POST auth/login/`, `POST auth/refresh/`, `POST auth/logout/` (blacklists refresh token), `GET auth/me/` |
| Users | `users/` CRUD (`DELETE` deactivates, users are never hard-deleted) |
| Branches | `branches/` CRUD |
| Catalogue | `categories/`, `medicines/` (`?search=`, `?category=`, `?low_stock=true`, `?expiring_within_days=30`; `DELETE` is a soft delete) |
| Inventory | `inventory/batches/` (list/create/retrieve/patch; `?branch=&medicine=&expired=`), `POST inventory/batches/{id}/adjust/`, `inventory/movements/` (read-only; `?branch=&medicine=&movement_type=&date_from=&date_to=`) |
| Billing | `POST invoices/`, `GET invoices/`, `GET invoices/{id}/`, `POST invoices/{id}/void/` |

`low_stock` means total sellable stock across your branches is `<= 10` units (constant `LOW_STOCK_THRESHOLD` in `apps/medicines/filters.py`).

### Errors

Every error uses one envelope: `{"error": {"code": "...", "message": "...", "details": {...}}}`.

| Status | Meaning | Example codes |
|---|---|---|
| 400 | Validation / business-rule violation | `validation_error`, `discount_exceeds_subtotal`, `invalid_medicine`, `branch_required` |
| 401 | Not authenticated | `not_authenticated` |
| 403 | Role not allowed | `permission_denied` |
| 404 | Not found **or outside your branches** | `not_found` |
| 409 | Conflict | `insufficient_stock`, `duplicate_batch`, `idempotency_conflict`, `invoice_already_void`, `protected_reference` |

## Roles and permissions

| Capability | Super Admin | Branch Admin | Staff |
|---|---|---|---|
| Manage branches | all (CRUD) | view own | view own |
| Manage users | all | create/edit **Staff** in own branches only | none (403) |
| Medicines | full CRUD | create/edit/view/soft-delete | read-only |
| Inventory: view | all branches | own branches | own branches |
| Inventory: add/adjust stock | all | own branches | **403** |
| Create invoice | any active branch | own branches | own branches |
| View invoices | all | own branches | only ones they created |
| Void invoice | yes | own branches | **403** |

Deactivated users, and users whose branches are all deactivated, cannot log in, refresh, or use an existing access token.

## Example flow (curl)

```bash
BASE=http://localhost:8000/api/v1

# 1. log in (seeded Branch Admin of Kathmandu)
TOKEN=$(curl -s $BASE/auth/login/ -H 'Content-Type: application/json' \
  -d '{"username":"admin_ktm","password":"Demo-pass-123"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access"])')
AUTH="Authorization: Bearer $TOKEN"

# 2. find ids
curl -s "$BASE/auth/me/" -H "$AUTH"                         # your branch id
curl -s "$BASE/medicines/?search=PARA-500" -H "$AUTH"       # medicine id

# 3. add stock (creates the batch and a PURCHASE ledger entry)
curl -s $BASE/inventory/batches/ -H "$AUTH" -H 'Content-Type: application/json' -d '{
  "branch": 1, "medicine": 1, "batch_number": "PARA-NEW-1",
  "expiry_date": "2027-12-31", "quantity": 100, "cost_price": "2.10" }'

# 4. sell (idempotent: re-running with the same key returns the same invoice with 200)
curl -s $BASE/invoices/ -H "$AUTH" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: order-0001' -d '{
  "branch": 1, "customer_name": "John Doe", "discount_amount": "1.00", "tax_amount": "0.00",
  "items": [{"medicine": 1, "quantity": 2}, {"medicine": 3, "quantity": 1}] }'

# 5. adjust, inspect the ledger, void
curl -s -X POST $BASE/inventory/batches/1/adjust/ -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"quantity_change": -3, "reason": "Damaged in storage"}'
curl -s "$BASE/inventory/movements/?medicine=1" -H "$AUTH"
curl -s -X POST $BASE/invoices/1/void/ -H "$AUTH" -H 'Content-Type: application/json' -d '{"reason":"Returned"}'
```

## Database overview

```mermaid
erDiagram
    BRANCH ||--o{ USER_BRANCHES : has
    USER   ||--o{ USER_BRANCHES : belongs
    CATEGORY ||--o{ MEDICINE : groups
    BRANCH ||--o{ INVENTORY_BATCH : stocks
    MEDICINE ||--o{ INVENTORY_BATCH : "stocked as"
    INVENTORY_BATCH ||--o{ STOCK_MOVEMENT : "ledger"
    BRANCH ||--o{ INVOICE : issues
    USER ||--o{ INVOICE : creates
    INVOICE ||--|{ INVOICE_ITEM : contains
    MEDICINE ||--o{ INVOICE_ITEM : sold
    INVOICE_ITEM ||--|{ INVOICE_ITEM_ALLOCATION : "drawn from"
    INVENTORY_BATCH ||--o{ INVOICE_ITEM_ALLOCATION : supplies
    INVOICE_ITEM ||--o{ STOCK_MOVEMENT : "SALE / VOID_RETURN"
    BRANCH ||--o{ INVOICE_COUNTER : numbers
```

Database-level guarantees (in addition to application checks):

* `inventory_batch`: `UNIQUE(branch, medicine, batch_number)`, `CHECK(quantity >= 0)`, index `(branch, medicine, expiry_date)`
* `stock_movement`: append-only trigger; `CHECK(quantity_after = quantity_before + quantity_change)`; partial `UNIQUE(invoice_item, batch)` for `SALE` and for `VOID_RETURN`
* `invoice`: `UNIQUE(invoice_number)`, partial `UNIQUE(created_by, idempotency_key)`, `CHECK(total = subtotal - discount + tax)`, non-negative amounts
* `invoice_item`: `UNIQUE(invoice, medicine)`, `CHECK(quantity > 0)`, `CHECK(line_total = unit_price * quantity)`
* `medicine`: `CHECK(price >= 0)`; all inventory/billing foreign keys are `PROTECT`

## Assumptions

* Branch ids supplied in a request **body** that the caller cannot write to return **400** (invalid choice). The 404 rule applies to addressing existing objects by URL.
* Users are deactivated, never deleted. `DELETE /users/{id}/` sets `is_active=false`.
* Branch Admins manage only Staff; they see only Staff who share one of their branches. When they edit a user's branches, memberships outside their own branches are preserved.
* Stock cannot be received with a past expiry date, so already-expired stock can only arise through the passage of time.
* Medicines have a single global price; discount and tax are invoice-level absolute amounts.
