"""PostgreSQL integration tests. No real provider, Redis or project databases."""
import asyncio
import base64
import hmac
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pgserver
import psycopg2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT))
        patch.setenv("PYTHON_DOTENV_DISABLED", "1")
        patch.setenv("REDIS_PORT", "6379")
        patch.setenv("CASHFREE_SECRET_KEY", "test-only-key")
        for caller in ("PAYMENT", "ORDER"):
            patch.setenv(caller + "_INTERNAL_TOKEN", uuid4().hex)
        server = pgserver.get_server(tmp_path_factory.mktemp("postgres"))
        services = SimpleNamespace()
        engines = []
        try:
            for name in ("product", "cart", "order", "payment"):
                path = ROOT / "services" / (name + "-service")
                conn = psycopg2.connect(server.get_uri())
                conn.autocommit = True
                with conn.cursor() as cursor:
                    cursor.execute("CREATE DATABASE test_" + name)
                conn.close()
                patch.setenv("DATABASE_URL_" + name.upper() + "_SERVICE", server.get_uri("test_" + name).replace("postgresql:", "postgresql+psycopg2:"))
                if name in ("product", "cart"):
                    prior = {"product": "a49dce984f21", "cart": "d239da17c0ad"}[name]
                    subprocess.run([sys.executable, "-m", "alembic", "upgrade", prior],
                                   cwd=path, check=True)
                    legacy = psycopg2.connect(server.get_uri("test_" + name))
                    with legacy, legacy.cursor() as cursor:
                        if name == "product":
                            cursor.execute("""INSERT INTO products
                                (id, product_name, product_brand, product_category, product_price, sales_price)
                                VALUES ('legacy', 'Pen', 'Test', 'Office', 2.675, 1.005)""")
                        else:
                            cursor.execute("""INSERT INTO carts (id, user_id, product_id, quantity, price)
                                VALUES ('legacy', 'old', 'legacy', 1, 1.005)""")
                    legacy.close()
                subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                               cwd=path, check=True)
                # Each service has its own top-level app package.
                for key in list(sys.modules):
                    if key == "app" or key.startswith("app."):
                        del sys.modules[key]
                patch.syspath_prepend(str(path))
                route = import_module("app.inventory" if name == "product" else
                                      f"app.route.{name}_route")
                db = import_module("app.db.db" if name == "cart" else "app.db.database")
                engines.append(db.engine)
                app = FastAPI()
                app.include_router(route.router, prefix="/orders" if name == "order" else "")
                if name in ("cart", "order"):
                    app.include_router(route.internal)
                if name == "payment":
                    app.include_router(route.webhook_router)
                    services.worker = import_module("app.core.recovery")
                from shared.observability import install
                snapshot = import_module("app.monitoring").snapshot if name in ("order", "payment") else None
                install(app, name, snapshot)
                setattr(services, name, SimpleNamespace(client=TestClient(app), route=route,
                        db=db.SessionLocal, model=import_module(f"app.model.{name}")))
                sys.path.remove(str(path))
            yield services
        finally:
            for engine in engines:
                engine.dispose()
            server.cleanup()


def seed(product):
    with product.db() as db:
        item = product.model.Product(product_name="Pen", product_brand="Test",
                                     product_category="Office", product_price=20, sales_price=12.50)
        db.add(item)
        db.flush()
        key = item.id
        db.add(product.model.Inventory(product_id=key, on_hand=1))
        db.commit()
        return key


def test_last_unit_and_expiry(stack):
    from shared.internal import headers_for
    product = stack.product
    key = seed(product)

    def request_hold(_):
        return product.client.post(f"/internal/reservations/{uuid4()}",
            headers=headers_for("ORDER"), json={"quantities": {key: 1}}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(request_hold, range(2))) == [200, 409]
    with product.db() as db:
        hold = db.query(product.model.Reservation).filter_by(product_id=key).one()
        hold.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
        old_id = hold.order_id
    assert request_hold(None) == 200
    assert product.client.post(f"/internal/reservations/{old_id}/confirm",
                               headers=headers_for("ORDER")).status_code == 409
    assert request_hold(None) == 409


def test_authentication(stack):
    pay = stack.payment.client
    assert pay.post("/payments/webhook", json={}).status_code == 401
    assert pay.post("/internal/payments", json={}).status_code == 403
    assert pay.post("/payments/create", json={}).status_code in (404, 405)
    assert pay.get("/payments/history/another").status_code == 401
    assert stack.order.client.post("/internal/orders/x/payment-status", json={}).status_code == 403
    assert stack.order.client.patch("/orders/x/payment-status", json={}).status_code == 404


@pytest.mark.parametrize("outcome", ["paid", "expired", "late"])
def test_payment_recovery(stack, monkeypatch, outcome):
    from shared.dependencies import TokenData, get_current_user
    from shared.internal import headers_for
    product, order, pay, cart = stack.product, stack.order, stack.payment, stack.cart
    key = seed(product)
    user = TokenData(user_id="buyer", email="buyer@example.org", role="USER")
    for svc in (order, pay):
        svc.client.app.dependency_overrides[get_current_user] = lambda: user
    with cart.db() as db:
        db.add(cart.model.Cart(user_id="buyer", product_id=key, quantity=3, price=12.5))
        db.commit()
    monkeypatch.setattr(cart.route, "get_redis", Mock())
    provider = pay.route.checkout.CashfreeClient
    cf_id = uuid4().hex
    create = AsyncMock(return_value=dict(cf_order_id=cf_id, order_status="ACTIVE",
                                         payment_session_id="session"))
    monkeypatch.setattr(provider, "create_order", create)

    def call(service, path, payload=None):
        target = {order.route.checkout.PRODUCT: product, order.route.checkout.PAYMENT: pay, order.route.checkout.CART: cart}[service]
        response = target.client.post("/internal/" + path, headers=headers_for("ORDER"), json=payload)
        if response.status_code == 409:
            from fastapi import HTTPException
            raise HTTPException(409, response.json()["detail"])
        assert response.is_success, response.text
        return response.json()

    monkeypatch.setattr(order.route.checkout, "post", call)
    request_key = {"Idempotency-Key": str(uuid4()), "X-Request-ID": uuid4().hex}
    response = order.client.post("/orders", headers=request_key, json={"items": [{"product_id": key, "quantity": 1}],
                                                   "user_id": "other", "amount": 1})
    assert response.status_code == 201, response.text
    assert response.headers["x-request-id"] == request_key["X-Request-ID"]
    oid = response.json()["order"]["id"]
    assert create.await_args.kwargs["amount"] == 12.5
    assert create.await_args.kwargs["user_id"] == "buyer"
    resumed = order.client.post("/orders", headers=request_key, json={"items": [{"product_id": key, "quantity": 1}]})
    assert resumed.json()["order"]["id"] == oid
    assert create.await_count == 1
    verify = "/payments/verify/" + oid
    user.user_id = "other"
    assert pay.client.post(verify).status_code == 404
    assert pay.client.get("/payments/" + oid).status_code == 404
    assert pay.client.get("/payments/history/buyer").status_code == 403
    user.user_id = "buyer"
    data = dict(order_id=oid, order_amount=1, order_currency="INR", order_status="PAID", cf_order_id=cf_id)
    monkeypatch.setattr(provider, "get_order", AsyncMock(return_value=data))
    assert pay.client.post(verify).status_code == 409
    data.update(order_amount=12.5, order_status="ACTIVE")
    assert pay.client.post(verify).json()["status"] == "PENDING"
    # Failed signed attempts must not close the still-active provider order.
    body = json.dumps({"data": {"order": {"order_id": oid},
                                 "payment": {"cf_payment_id": "try1", "payment_status": "FAILED"}}}).encode()
    signed = base64.b64encode(hmac.digest(b"test-only-key", b"123" + body, "sha256")).decode()
    for _ in range(2):
        result = pay.client.post("/webhook/cashfree", content=body,
            headers={"x-webhook-timestamp": "123", "x-webhook-signature": signed})
        assert result.status_code == 200
    with pay.db() as db:
        assert db.query(pay.model.AttemptEvent).filter_by(order_id=oid).count() == 1
        assert db.query(pay.model.Payment).filter_by(order_id=oid).one().status.value == "PENDING"
    if outcome == "late":
        with product.db() as db:
            db.query(product.model.Reservation).filter_by(order_id=oid).one().expires_at = datetime.utcnow()
            db.commit()
        assert product.client.post(f"/internal/reservations/{uuid4()}", headers=headers_for("ORDER"),
                                   json={"quantities": {key: 1}}).status_code == 200
    data.update(order_status="EXPIRED" if outcome == "expired" else "PAID")
    raw = json.dumps({"data": {"order": {"order_id": oid}}}).encode()
    signature = base64.b64encode(hmac.digest(b"test-only-key", b"123" + raw, "sha256")).decode()
    headers = {"x-webhook-timestamp": "123", "x-webhook-signature": signature}
    assert pay.client.post("/webhook/cashfree", content=raw + b" ", headers=headers).status_code == 401
    if outcome != "paid":  # the paid case exercises recovery without a redirect or webhook
        for _ in range(2):
            assert pay.client.post("/webhook/cashfree", content=raw, headers=headers).status_code == 200
    worker = stack.worker
    monkeypatch.setattr(worker, "deliver", AsyncMock(side_effect=ConnectionError))
    with pytest.raises(ConnectionError):
        asyncio.run(worker.process_job(oid))
    assert pay.client.post(verify).json()["sync_pending"]
    assert order.client.get("/orders/" + oid).json()["status"] == "pending"

    async def deliver(body):
        from shared.observability import reference
        if pay.client.post(verify).json()["sync_pending"]:
            assert reference.get() == request_key["X-Request-ID"]
        response = order.client.post(f"/internal/orders/{oid}/payment-status",
                                     headers=headers_for("PAYMENT"), json=body)
        if response.status_code == 409:
            from fastapi import HTTPException
            raise HTTPException(409, response.json()["detail"])
        assert response.is_success, response.text
        return response.json()["state"]

    monkeypatch.setattr(worker, "deliver", deliver)
    asyncio.run(worker.process_job(oid))
    asyncio.run(worker.process_job(oid))  # repeated delivery after lost acknowledgement
    assert not pay.client.post(verify).json()["sync_pending"]
    if outcome == "paid":
        data.update(order_status="EXPIRED")
        asyncio.run(worker.reconcile(oid))
        assert pay.client.post(verify).json()["status"] == "SUCCESS"
        retry = order.client.post("/orders", headers=request_key,
                                  json={"items": [{"product_id": key, "quantity": 1}]})
        assert retry.json()["order"]["id"] == oid
        assert retry.json()["payment_session_id"] is None
    expected = {"paid": "confirmed", "late": "payment_review", "expired": "payment_failed"}
    assert order.client.get("/orders/" + oid).json()["status"] == expected[outcome]
    with cart.db() as db:
        assert db.query(cart.model.Cart).filter_by(product_id=key).one().quantity == (2 if outcome == "paid" else 3)
    with product.db() as db:
        assert db.get(product.model.Inventory, key).on_hand == (0 if outcome == "paid" else 1)
        if outcome == "expired":
            assert product.route.available(db, db.get(product.model.Inventory, key)) == 1


def test_admin_inventory(stack):
    from shared.dependencies import TokenData, get_current_user
    from shared.internal import headers_for
    from fastapi import HTTPException

    product = stack.product
    key = seed(product)
    url = "/api/products/admin/inventory?ids=" + key
    user = TokenData(user_id="staff", email="staff@example.org", role="USER")
    product.client.app.dependency_overrides[get_current_user] = lambda: user
    assert product.client.get(url).status_code == 403
    user.role = "ADMIN"
    with product.db() as db:
        product.route.update_inventory(db, key, 8, 1)
        db.commit()
    assert product.client.post(f"/internal/reservations/{uuid4()}", headers=headers_for("ORDER"),
                               json={"quantities": {key: 3}}).status_code == 200
    assert product.client.get(url).json()[key] == {"on_hand": 8, "reserved": 3, "available": 5}
    for target, expected in [(2, 8), (10, 1)]:
        with product.db() as db, pytest.raises(HTTPException) as caught:
            product.route.update_inventory(db, key, target, expected)
        assert caught.value.status_code == 409
    with product.db() as db:
        product.route.update_inventory(db, key, 3, 8)
        db.commit()
    assert product.client.get(url).json()[key]["available"] == 0


def test_retry_after_lost_reservation_and_price_change(stack, monkeypatch):
    from fastapi import HTTPException
    from shared.dependencies import TokenData, get_current_user
    from shared.internal import headers_for
    product, order = stack.product, stack.order
    buyer = TokenData(user_id="retry", email="retry@example.org", role="USER")
    order.client.app.dependency_overrides[get_current_user] = lambda: buyer
    first, second = seed(product), seed(product)
    with product.db() as db:
        db.get(product.model.Product, first).sales_price = Decimal("1.005")
        db.get(product.model.Product, second).sales_price = Decimal("0.10")
        db.get(product.model.Inventory, second).on_hand = 3
        db.commit()
    headers = {"Idempotency-Key": str(uuid4())}
    basket = {"items": [{"product_id": first, "quantity": 1}, {"product_id": second, "quantity": 3}]}
    paths = []

    def call(service, path, payload):
        paths.append(path)
        if service == order.route.checkout.PAYMENT:
            assert payload["amount"] == "1.31"
            return {"payment_session_id": "session", "payment_mode": "sandbox"}
        result = product.client.post("/internal/" + path, headers=headers_for("ORDER"), json=payload)
        assert result.is_success, result.text
        if len(paths) == 1:
            raise HTTPException(503, "Response lost")
        return result.json()

    monkeypatch.setattr(order.route.checkout, "post", call)
    assert order.client.post("/orders", headers=headers, json=basket).status_code == 503
    with product.db() as db:
        db.get(product.model.Product, first).sales_price = Decimal("50.00")
        db.commit()
    result = order.client.post("/orders", headers=headers, json=basket)
    assert result.status_code == 201, result.text
    assert result.json()["order"]["total_amount"] == "1.31"
    assert len(paths) == 3 and paths[0] == paths[1] and paths[2] == "payments"
    assert product.client.get(f"/api/products/availability/{first}").json()["available"] == 0


def test_concurrent_checkout_and_key_scope(stack, monkeypatch):
    from shared.dependencies import TokenData, get_current_user
    order = stack.order
    buyer = TokenData(user_id="one", email="one@example.org", role="USER")
    order.client.app.dependency_overrides[get_current_user] = lambda: buyer
    key = str(uuid4())
    calls = []

    def call(service, path, payload):
        calls.append(path)
        if path == "payments":
            return {"payment_session_id": payload["order_id"], "payment_mode": "sandbox"}
        return {"expires_at": (datetime.utcnow() + timedelta(minutes=15)).isoformat() + "Z",
                "items": [{"product_id": "x", "product_name": "Pen", "price": "0.10", "quantity": 1}]}

    monkeypatch.setattr(order.route.checkout, "post", call)

    def buy(identity, quantity=1):
        return order.client.post("/orders", headers={"Idempotency-Key": identity},
                                 json={"items": [{"product_id": "x", "quantity": quantity}]})

    with ThreadPoolExecutor(2) as pool:
        one, two = pool.map(buy, [key, key])
    assert one.status_code == two.status_code == 201
    assert one.json() == two.json()
    assert len(calls) == 2
    assert buy(key, 2).status_code == 409
    assert buy("invalid").status_code == 422
    another = buy(str(uuid4()))
    assert another.json()["order"]["id"] != one.json()["order"]["id"]
    buyer.user_id = "two"
    assert buy(key).json()["order"]["user_id"] == "two"
    assert len(calls) == 6


def test_missing_product_and_outage(stack, monkeypatch):
    from shared.internal import headers_for
    from fastapi import HTTPException
    import httpx
    result = stack.product.client.post(f"/internal/reservations/{uuid4()}",
        headers=headers_for("ORDER"), json={"quantities": {"missing": 1}})
    assert result.status_code == 404
    post = stack.order.route.checkout.post
    monkeypatch.setattr(httpx, "post", Mock(return_value=result))
    with pytest.raises(HTTPException) as missing:
        post(stack.order.route.checkout.PRODUCT, "reservations/test")
    assert missing.value.status_code == 404
    monkeypatch.setattr(httpx, "post", Mock(side_effect=httpx.ReadTimeout("timeout")))
    with pytest.raises(HTTPException) as timeout:
        post(stack.order.route.checkout.PRODUCT, "reservations/test")
    assert timeout.value.status_code == 503


def test_money_and_state_rules(stack):
    from shared.money import rupees
    assert rupees("1.005") == Decimal("1.01")
    assert rupees("1.004") == Decimal("1.00")
    for invalid in ("NaN", "-0.01", "100000000.00"):
        with pytest.raises(ValueError):
            rupees(invalid)
    status = stack.payment.model.PaymentStatus
    transition = stack.worker.next_status
    for state in ("ACTIVE", "UNKNOWN", None, "PENDING"):
        assert transition(status.PENDING, state) == status.PENDING
    for state in ("EXPIRED", "TERMINATED"):
        assert transition(status.PENDING, state) == status.FAILED
        assert transition(status.SUCCESS, state) == status.SUCCESS
    assert transition(status.FAILED, "PAID") == status.SUCCESS


def test_legacy_prices_migrate_to_decimal(stack):
    with stack.product.db() as db:
        item = db.get(stack.product.model.Product, "legacy")
        assert item.product_price == Decimal("2.68")
        assert item.sales_price == Decimal("1.01")
    with stack.cart.db() as db:
        assert db.get(stack.cart.model.Cart, "legacy").price == Decimal("1.01")


def test_checkout_monitoring(stack):
    from datetime import timezone
    order, payment = stack.order, stack.payment
    key = str(uuid4())
    with order.db() as db:
        db.add(order.model.Order(id=key, order_number=key, user_id="metrics", total_amount=1,
            status="pending", created_at=datetime.now(timezone.utc) - timedelta(minutes=21)))
        db.commit()
    response = order.client.get("/internal/metrics", headers={"X-Request-ID":"invalid"})
    assert len(response.headers["x-request-id"]) == 32
    assert "buyzaar_long_pending_orders 1" in response.text.splitlines()
    with payment.db() as db:
        db.add(payment.model.Payment(order_id=key, user_id="metrics", amount=1,
                                     status=payment.model.PaymentStatus.SUCCESS))
        db.add(payment.model.CheckoutJob(order_id=key, due_at=datetime.utcnow()+timedelta(minutes=1),
                                         result_since=datetime.utcnow()-timedelta(minutes=3)))
        db.commit()
    metrics = payment.client.get("/internal/metrics").text.splitlines()
    assert "buyzaar_undelivered_results 1" in metrics
    assert "buyzaar_paid_awaiting_ack 1" in metrics


def test_legacy_unreserved_order_failure_and_request_id(stack, monkeypatch):
    from shared.internal import headers_for
    product, order, pay = stack.product, stack.order, stack.payment
    oid = str(uuid4())
    with order.db() as db:
        db.add(order.model.Order(id=oid, order_number=oid, user_id="legacy", total_amount=Decimal("10.00"), status="pending"))
        db.commit()
    with pay.db() as db:
        payment = pay.model.Payment(order_id=oid, user_id="legacy", amount=Decimal("10.00"),
                                    status=pay.model.PaymentStatus.FAILED)
        db.add(payment)
        db.add(pay.model.CheckoutJob(order_id=oid, request_id="a" * 32, due_at=datetime.utcnow()))
        db.flush()
        pay.route.checkout.payments.queue_result(db, payment, pay.model.PaymentStatus.FAILED)
        db.commit()
        assert db.get(pay.model.CheckoutJob, oid).request_id == "a" * 32

    def call(service, path, payload=None):
        assert service == order.route.checkout.PRODUCT
        response = product.client.post("/internal/" + path, headers=headers_for("ORDER"), json=payload)
        if response.status_code == 409:
            from fastapi import HTTPException
            raise HTTPException(409, response.json()["detail"])
        assert response.is_success, response.text
        return response.json()

    monkeypatch.setattr(order.route.checkout, "post", call)

    async def deliver(body):
        response = order.client.post(f"/internal/orders/{oid}/payment-status",
                                     headers=headers_for("PAYMENT"), json=body)
        assert response.is_success, response.text
        return response.json()["state"]

    monkeypatch.setattr(stack.worker, "deliver", deliver)
    asyncio.run(stack.worker.process_job(oid))
    with order.db() as db:
        updated = db.get(order.model.Order, oid)
        assert updated.status == "payment_failed"
        assert updated.payment_status == order.model.PaymentStatus.CANCELLED
