"""PostgreSQL integration tests. No real provider, Redis or project databases."""
import asyncio
import base64
import hmac
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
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
    provider = pay.route.CashfreeClient
    cf_id = uuid4().hex
    create = AsyncMock(return_value=dict(cf_order_id=cf_id, order_status="ACTIVE",
                                         payment_session_id="session"))
    monkeypatch.setattr(provider, "create_order", create)

    def call(service, path, payload=None):
        target = {order.route.PRODUCT: product, order.route.PAYMENT: pay, order.route.CART: cart}[service]
        response = target.client.post("/internal/" + path, headers=headers_for("ORDER"), json=payload)
        if response.status_code == 409:
            from fastapi import HTTPException
            raise HTTPException(409, response.json()["detail"])
        assert response.is_success, response.text
        return response.json()

    monkeypatch.setattr(order.route, "post", call)
    response = order.client.post("/orders", json={"items": [{"product_id": key, "quantity": 1}],
                                                   "user_id": "other", "amount": 1})
    assert response.status_code == 201, response.text
    oid = response.json()["order"]["id"]
    assert create.await_args.kwargs["amount"] == 12.5
    assert create.await_args.kwargs["user_id"] == "buyer"
    resumed = order.client.post("/orders", json={"items": [{"product_id": key, "quantity": 1}]})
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
