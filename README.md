# Buyzaar

[Read the portfolio case study](./PORTFOLIO.md)

## Overview

Buyzaar is a full-stack e-commerce project that combines a responsive storefront, a role-based admin dashboard, and an AI shopping assistant that recommends products from the store's own catalog. It covers the shopping journey from product discovery and reviews to cart management, Cashfree sandbox checkout, and order history.

## What I built

- **Storefront** — Product search, category browsing, filters, product details, ratings and reviews, and a responsive layout with light and dark themes.
- **Customer accounts** — Registration, sign-in, profile and avatar management, and order history. JWT cookies carry authentication, and role checks protect admin features.
- **Cart and checkout** — Stock-aware quantity changes, server-side price and availability checks, Cashfree sandbox checkout, and payment status pages.
- **AI shopping assistant** — Natural-language product discovery for requests like “Suggest a phone under ₹10,000.” Responses include matching product cards with images, prices, and links. The UI flags requests outside the catalog's scope.
- **Admin dashboard** — Manage products and images, inspect orders and payment states, review user accounts, and monitor or rebuild the recommendation index. The AI tools also let admins inspect similarity scores.

## Architecture

```mermaid
flowchart LR
    Store["React storefront and admin"] --> Gateway["Nginx API gateway"]
    Gateway --> Commerce["User · Product · Cart · Review · Order · Payment"]
    Gateway --> AI["Recommendation"]
    Commerce --> Databases[("Service-owned PostgreSQL databases")]
    Commerce --> Redis[("Redis")]
    AI --> Redis
    AI --> Vectors[("PostgreSQL + pgvector")]
    Commerce --> Cashfree["Cashfree Sandbox"]
    Commerce --> Cloudinary["Cloudinary"]
    Commerce -->|Product changes| Inngest
    Inngest --> AI
    AI --> Groq
```

- **Seven FastAPI services** — User, Product, Cart, Review, Order, Payment, and Recommendation. An Nginx API gateway routes requests to the appropriate service. Services call one another over HTTP where their workflows overlap.
- **Database per service** — Neon PostgreSQL provides relational storage. The Recommendation service uses pgvector to search product embeddings by cosine distance.
- **Caching and media** — Redis uses cache-aside for product, cart, review, and recommendation lookups. Cloudinary stores product images and user avatars.
- **Event-driven indexing** — Inngest handlers update or remove embeddings in response to product creation, updates, and deletion. An admin-triggered batch sync can rebuild the index from the catalog.

## Engineering decisions

- **Calculate totals on the server** — For a new checkout, the Order service validates prices and stock using the Product service before calculating the total.
- **Handle repeated payment notifications** — Once a payment is recorded as successful, the webhook handler ignores subsequent notifications for that order.
- **Refresh frequently viewed catalog data** — Product changes invalidate the Redis cache for featured products so the next request can fetch fresh data.
- **Set rate limits by endpoint** — Nginx uses separate limits for authentication, general API traffic, payments, and AI chat.

## How checkout works

```mermaid
sequenceDiagram
    actor Shopper
    participant Order as Order service
    participant Product as Product service
    participant Payment as Payment service
    participant Cashfree
    participant Cart as Cart service
    Shopper->>Order: Start checkout
    Order->>Product: Validate prices and stock
    Order->>Payment: Request payment session
    Payment->>Cashfree: Create sandbox session
    Payment-->>Shopper: Return checkout session via Order
    Shopper->>Cashfree: Complete payment
    Cashfree->>Payment: Send signed webhook via gateway
    Payment->>Payment: Verify signature
    opt Confirmed payment
        Payment->>Order: Update order status
        Payment->>Cart: Clear purchased cart
    end
```

1. The Order service reuses a recent pending checkout when its items and quantities match. For a new checkout, it checks current prices and stock before calculating the total.
2. The Payment service creates a Cashfree sandbox session so the shopper can complete payment through Cashfree Checkout.
3. The Payment service verifies the webhook signature before processing the event. A confirmed payment updates the order and triggers cart cleanup.

## Technology stack

- **Frontend** — React 19, TypeScript, Vite, React Router 7, Redux Toolkit, TanStack Query, and Axios
- **UI** — Tailwind CSS 4, shadcn/ui, Radix UI, and Lucide
- **Backend** — Python, FastAPI, SQLAlchemy, Alembic, and Uvicorn
- **Data and AI** — Neon PostgreSQL, pgvector, Redis, LangChain, Hugging Face embeddings, Groq, and Inngest
- **Infrastructure and integrations** — Nginx, Docker Compose, Cloudinary, and Cashfree Sandbox

## Screenshots

![Buyzaar project screenshot 1](./screenshot/image.png)

![Buyzaar project screenshot 2](./screenshot/Screenshot%202026-07-26%20142319.png)

![Buyzaar project screenshot 3](./screenshot/Screenshot%202026-07-26%20142429.png)

## Repository layout

- [`client/`](./client) — React storefront and admin dashboard
- [`server/services/`](./server/services) — FastAPI services and their database migrations
- [`server/shared/`](./server/shared) — Shared authentication, Redis, and Cloudinary utilities
- [`server/gateway/nginx.conf`](./server/gateway/nginx.conf) — Gateway routing and rate limits
- [`docker-compose.yml`](./docker-compose.yml) — Local containers for the client, gateway, and services

## Run locally

1. Install Docker with Compose. Provision PostgreSQL databases for the seven services and enable pgvector support for the Recommendation database. Make a Redis instance reachable from the containers. PostgreSQL and Redis are external dependencies of the checked-in Compose file.
2. Create `server/.env` and configure the following settings.

   | Settings | Purpose |
   | --- | --- |
   | `DATABASE_URL_USER_SERVICE`, `DATABASE_URL_PRODUCT_SERVICE`, `DATABASE_URL_CART_SERVICE`, `DATABASE_URL_REVIEW_SERVICE`, `DATABASE_URL_ORDER_SERVICE`, `DATABASE_URL_PAYMENT_SERVICE`, `DATABASE_URL_RECOMMENDATION_SERVICE` | PostgreSQL connection URL for each service |
   | `JWT_SECRET_KEY` | Shared JWT signing secret |
   | `REDIS_HOST`, `REDIS_PORT`, `REDIS_USER`, `REDIS_PASSWORD` | Redis connection details. Set `REDIS_URL` for the Recommendation service if it needs an explicit Redis URL. |
   | `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | Image uploads |
   | `CASHFREE_APP_ID`, `CASHFREE_SECRET_KEY` | Cashfree sandbox credentials |
   | `GROQ_API_KEY`, `GROQ_MODEL` | Groq API access and optional model override |
   | `INNGEST_DEV`, `INNGEST_SIGNING_KEY` | Inngest environment and signing key. Connect the Inngest runner to the Recommendation service's `/api/inngest` endpoint for automatic index updates. |
   | `PRODUCT_SERVICE_URL=http://product-service:8000` | Container-to-container address for catalog requests |

3. Create `client/.env.local` and set `VITE_API_BASE_URL=http://localhost`.
4. Build the containers and apply database migrations. Compose applies the Payment and Recommendation migrations when those services start.

   ```sh
   docker compose build
   docker compose run --rm user-service alembic upgrade head
   docker compose run --rm product-service alembic upgrade head
   docker compose run --rm cart-service alembic upgrade head
   docker compose run --rm review-service alembic upgrade head
   docker compose run --rm order-service alembic upgrade head
   docker compose up -d
   ```

5. Open the [storefront](http://localhost:5173), the [gateway health endpoint](http://localhost/health), or the [admin recommendation dashboard](http://localhost:5173/admin/rag) with an admin account.

## API documentation

FastAPI exposes Swagger UI at `/auth/docs`, `/api/products/docs`, `/api/carts/docs`, `/review/docs`, `/orders/docs`, and `/payments/docs` through the local gateway. The Recommendation service exposes `/api/recommendation/docs` on its own listener. Its application routes include `/api/rag`, `/api/chat`, and `/api/inngest`.
