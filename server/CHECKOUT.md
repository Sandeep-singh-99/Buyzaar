# Checkout rollout and recovery

## P1 rollout

Deploy the client and Order API together. Both Order route prefixes require an `Idempotency-Key` header containing a UUID on checkout creation. The client creates the key over HTTPS or localhost and keeps it in session storage for retries in the same tab. Other clients should generate a fresh UUID per intended purchase and reuse it after a timeout.

- Repeating the key for the same account, quantities and shipping address reuses the order and active payment session. A different basket or address with that key returns 409. A different account can use the same UUID independently.
- If the order has closed or the hold has expired, the response includes the existing order without a payable session. The storefront opens the verification page. Check the provider result before starting another payment.
- The [Order service](services/order-service/app/services/checkout.py) requests all prices and stock in one reservation. A missing product returns 404, insufficient stock returns 409 and an upstream timeout returns 503. An interrupted reservation retains its unit prices for retries.
- Prices use INR with two decimal places. Round half up per unit before multiplying. Product and Cart migrations convert existing floating-point prices. Check for values outside 0 through 99,999,999.99 before migration. Allow a maintenance window for the column conversions and clear stale cached catalog and cart responses during rollout.
- [Payment](services/payment-service/app/services/checkout.py) records distinct signed attempt statuses when Cashfree supplies an attempt ID and status. Only a verified provider order settles the checkout. Unknown or active order states leave pending payments open. A confirmed payment cannot revert to failed.

### Database changes

Back up the databases and check each Alembic revision before upgrading. Use each service's own configuration. For databases created outside Alembic, compare the actual schema to the recorded history before proceeding.

| Service | Previous revision | P1 revision | Change |
| --- | --- | --- | --- |
| Product | a49dce984f21 | f10c15acbade | Decimal prices and reserved unit price |
| Cart | d239da17c0ad | f82d44ec9126 | Decimal unit price |
| Order | 39190f687338 | cac9238dd217 | Customer checkout keys and session state |
| Payment | ee7163eca5d8 | bec3988721cd | Signed payment attempt events |

For a Compose deployment with the previous revisions applied, run these commands from the repository root before opening checkout traffic.

```sh
docker compose build product-service cart-service order-service payment-service
docker compose run --rm --no-deps product-service alembic upgrade head
docker compose run --rm --no-deps cart-service alembic upgrade head
docker compose run --rm --no-deps order-service alembic upgrade head
docker compose run --rm --no-deps payment-service alembic upgrade head
```

Recreate the affected services and client together after the upgrades. The development startup hook that creates missing tables cannot alter existing price columns.

## Initial checkout setup

1. Drain existing checkout sessions and reconcile legacy paid orders with Cashfree before switching versions. Older orders have no reservation or delivery job. Do not replay all historical payments against current carts.
2. Configure separate random values for ORDER_INTERNAL_TOKEN and PAYMENT_INTERNAL_TOKEN in the ignored server/.env for local Compose. Generate each with Python using `python -c "import secrets; print(secrets.token_hex(32))"`. In production, provide the Order token only to Order and its receiving services (Product, Cart and Payment). Provide the Payment token only to Payment and Order. Use a private encrypted service network. Keep these credentials out of the browser.
3. Set FRONTEND_URL to the storefront origin (default http://localhost:5173). Keep the Cashfree app credentials and API base URL in the same environment. Configure the signed webhook at `/webhook/cashfree`. The return page uses the signed-in customer's session. A redirect does not confirm payment.
4. With a backup and each service's own database URL configured, run `alembic upgrade head` in Product, Cart, Order and Payment before starting traffic. Verify Alembic history first for databases originally created with SQLAlchemy create_all. Avoid stamping a database until its schema has been compared with the migration history. The Order migration for shipping fields also handles a missing status column on fresh installs.
5. Deploy all four services, gateway and client together. Product and Cart can create missing tables during development startup. The Payment Compose command runs its migrations and starts the retry worker inside FastAPI.
6. Use **Admin â†’ Products â†’ Edit â†’ Inventory** to set the total units on hand, including any units reserved for checkout. Existing products without inventory have zero availability. Enter starting stock for new products. Cart and Checkout display merchandise totals in INR, matching the existing Order calculation. No extra shipping or tax is charged here.

## Operational checks

- A reservation holds all lines for 15 minutes. Expired units become available without a scheduled cleanup. A failed attempt on an active provider order remains pending until the order is paid, expires or is terminated.
- Checkout jobs survive a Payment restart. The worker checks a new provider session after one minute and claims due jobs every three seconds. An unacknowledged claim is eligible for retry after 75 seconds. A signed webhook or authenticated verification can trigger reconciliation sooner. Monitor overdue checkout_jobs and worker warnings.
- If Order is unavailable, keep the payment record and job intact. Once Order recovers, the worker retries inventory and cart updates. A repeated confirmation cannot subtract the same reservation or cart purchase twice.
- A paid order with insufficient remaining stock or a released hold enters **payment_review**. Do not ship it automatically. Verify the provider record, arrange fulfillment or refund manually, and record the resolution. No automatic refunds are issued.
- The gateway exposes checkout through POST /orders. Payment creation and status callbacks are private. Public payment history, status and verification require the owner or an administrator.

## Isolated integration tests

From the repository root, install Python dependencies in a virtual environment and run both suites. The client tests use Node.js 24.

```sh
python -m pip install -r server/tests/requirements.txt
python -m pytest server/tests/test_checkout.py -q
node --test client/tests/checkout.test.mjs
```

The suite creates a disposable local PostgreSQL cluster with four databases, applies Alembic migrations, and exercises FastAPI routes. Cashfree, Redis and service-to-service network transport are simulated. A real sandbox smoke test should also verify the configured return URL, signed webhook delivery and the dashboard review queue.
