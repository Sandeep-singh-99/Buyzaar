# Checkout monitoring

Build and run with `docker compose -f docker-compose.yml -f compose.monitoring.yml up -d --build`. Payment applies Alembic revision e311cf14a672 on startup. Prometheus scrapes the six enabled services. Add the Recommendation target if enabling that service.

Open http://localhost:9090/alerts for alert states and /targets for scrape health. Search Docker Compose logs for the support reference shown on a failed checkout. The gateway assigns X-Request-ID. Order forwards it to Product and Payment. Payment stores it with the job and restores it for delivery to Order and Cart. Structured request logs include route templates, elapsed time and response status. Webhook logs link the incoming request to its checkout.

Review unacknowledged payment results older than two minutes and pending orders older than twenty minutes. Paid orders in manual review also trigger an alert. A slow cart acknowledgement can delay result delivery after Order confirms. Every alert requires two minutes of sustained evidence. Alerts appear locally in Prometheus. External paging requires a configured receiver.
