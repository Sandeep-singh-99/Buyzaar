# Checkout rollout and recovery

## Deploying the P0 changes

1. Drain existing checkout sessions and reconcile legacy paid orders with Cashfree before switching versions. Older orders have no reservation or delivery job. Do not replay all historical payments against current carts.
2. Configure separate random values for ORDER_INTERNAL_TOKEN and PAYMENT_INTERNAL_TOKEN in the ignored server/.env for local Compose. Generate each with Python using \`python -c "import secrets; print(secrets.token_hex(32))"\`. In production, provide the Order token only to Order and its receiving services (Product, Cart and Payment). Provide the Payment token only to Payment and Order. Use a private encrypted service network. Keep these credentials out of the browser.
3. Set FRONTEND_URL to the storefront origin (default http://localhost:5173). Keep the Cashfree app credentials and API base URL in the same environment. Configure the signed webhook at \`/webhook/cashfree\`. The return page uses the signed-in customer's session. A redirect does not confirm payment.
4. With a backup and each service's own database URL configured, run \`alembic upgrade head\` in Product, Cart, Order and Payment before starting traffic. Verify Alembic history first for databases originally created with SQLAlchemy create_all. Avoid stamping a database until its schema has been compared with the migration history. The Order migration for shipping fields also handles a missing status column on fresh installs.
5. Deploy all four services, gateway and client together. Product and Cart can create missing tables during development startup. The Payment Compose command runs its migrations and starts the retry worker inside FastAPI.
6. Use **Admin → Products → Edit → Inventory** to set the total units on hand, including any units reserved for checkout. Existing products without inventory have zero availability. Enter starting stock for new products. Cart and Checkout display merchandise totals in INR, matching the existing Order calculation. No extra shipping or tax is charged here.

## Operational checks

- A reservation holds all lines for 15 minutes. Expired units become available without a scheduled cleanup. A failed attempt on an active provider order remains pending until the order is paid, expires or is terminated.
- Checkout jobs survive a Payment restart. The worker checks a new provider session after one minute and claims due jobs every three seconds. An unacknowledged claim is eligible for retry after 75 seconds. A signed webhook or authenticated verification can trigger reconciliation sooner. Monitor overdue checkout_jobs and worker warnings.
- If Order is unavailable, keep the payment record and job intact. Once Order recovers, the worker retries inventory and cart updates. A repeated confirmation cannot subtract the same reservation or cart purchase twice.
- A paid order with insufficient remaining stock or a released hold enters **payment_review**. Do not ship it automatically. Verify the provider record, arrange fulfillment or refund manually, and record the resolution. No automatic refunds are issued.
- The gateway exposes checkout through POST /orders. Payment creation and status callbacks are private. Public payment history, status and verification require the owner or an administrator.

## Isolated integration tests

From the repository root, install dependencies in a virtual environment and run the suite.

\`\`\`sh
python -m pip install -r server/tests/requirements.txt
python -m pytest server/tests/test_checkout.py -q
\`\`\`

The suite creates a disposable local PostgreSQL cluster with four databases, applies Alembic migrations, and exercises FastAPI routes. Cashfree, Redis and service-to-service network transport are simulated. A real sandbox smoke test should also verify the configured return URL, signed webhook delivery and the dashboard review queue.
