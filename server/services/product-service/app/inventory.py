from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.model.product import Inventory, Product, Reservation
from shared.dependencies import TokenData, get_current_user
from shared.money import MAX_AMOUNT, rupees
from shared.internal import require_service

router = APIRouter()


class Basket(BaseModel):
    quantities: dict[str, int] = Field(min_length=1)


def available(db, stock):
    if stock is None:
        return 0
    # Expired holds stop counting automatically, even after a service outage.
    held = db.query(func.sum(Reservation.quantity)).filter(
        Reservation.product_id == stock.product_id,
        Reservation.state == "held", Reservation.expires_at > datetime.utcnow()
    ).scalar() or 0
    return stock.on_hand - held


@router.get("/api/products/admin/inventory")
def inventory_summary(ids: list[str] = Query(min_length=1, max_length=100),
                      db: Session = Depends(get_db), user: TokenData = Depends(get_current_user)):
    if user.role != "ADMIN":
        raise HTTPException(403, "Admin access required")
    holds = db.query(Reservation.product_id, func.sum(Reservation.quantity).label("reserved")).filter(
        Reservation.product_id.in_(ids), Reservation.state == "held",
        Reservation.expires_at > datetime.utcnow()
    ).group_by(Reservation.product_id).subquery()
    rows = db.query(Product.id, func.coalesce(Inventory.on_hand, 0),
                    func.coalesce(holds.c.reserved, 0)).outerjoin(
        Inventory, Inventory.product_id == Product.id
    ).outerjoin(holds, holds.c.product_id == Product.id).filter(Product.id.in_(ids))
    return {key: {"on_hand": total, "reserved": held, "available": total - held}
            for key, total, held in rows}


def update_inventory(db, product_id, total, expected, restock=0):
    # Lock the product too, so two admins cannot initialize the same missing balance.
    db.query(Product.id).filter(Product.id == product_id).with_for_update().one()
    stock = db.get(Inventory, product_id, with_for_update=True)
    current = stock.on_hand if stock else 0
    if expected is not None and current != expected:
        raise HTTPException(409, "Inventory changed. Review the latest count and try again.")
    if total is not None and restock:
        raise HTTPException(422, "Choose either a stock total or a restock quantity.")
    target = current + restock if total is None else total
    if target > 2147483647:
        raise HTTPException(422, "Stock exceeds the inventory limit.")
    reserved = current - available(db, stock)
    if target < reserved:
        raise HTTPException(409, f"At least {reserved} units are reserved for checkout.")
    if stock:
        stock.on_hand = target
    else:
        db.add(Inventory(product_id=product_id, on_hand=target))


@router.get("/api/products/availability/{product_id}")
def availability(product_id: str, db: Session = Depends(get_db)):
    return {"available": available(db, db.get(Inventory, product_id))}


@router.post("/internal/reservations/{order_id}", dependencies=[Depends(require_service("ORDER"))])
def reserve(order_id: UUID, basket: Basket, db: Session = Depends(get_db)):
    quantities = basket.quantities
    if any(q < 1 for q in quantities.values()):
        raise HTTPException(422, "Invalid quantity")
    # Consistent lock ordering prevents deadlocks for overlapping baskets.
    stocks = db.query(Inventory).filter(Inventory.product_id.in_(quantities)).order_by(
        Inventory.product_id).with_for_update().all()
    products = {x.id: x for x in db.query(Product).filter(Product.id.in_(quantities))}
    if len(products) != len(quantities):
        raise HTTPException(404, "A product no longer exists. Please update your cart.")
    if len(stocks) != len(quantities):
        raise HTTPException(409, "An item is out of stock. Please update your cart.")
    existing = {r.product_id: r for r in db.query(Reservation).filter_by(order_id=str(order_id))}
    now = datetime.utcnow()
    expiry = now + timedelta(minutes=15)
    if existing:
        if ({key: r.quantity for key, r in existing.items()} != quantities
                or any(r.state != "held" or r.expires_at <= now for r in existing.values())):
            raise HTTPException(409, "Reservation is no longer valid")
        expiry = next(iter(existing.values())).expires_at
    # One grouped query for the basket, independent of the number of line items.
    held = dict(db.query(Reservation.product_id, func.sum(Reservation.quantity)).filter(
        Reservation.product_id.in_(quantities), Reservation.state == "held",
        Reservation.expires_at > now).group_by(Reservation.product_id).all())
    items = []
    total = 0
    for stock in stocks:
        product = products[stock.product_id]
        qty = quantities[stock.product_id]
        previous = existing.get(product.id)
        price = rupees(previous.unit_price if previous and previous.unit_price is not None
                        else product.sales_price)
        total += qty * price
        if price <= 0 or total > MAX_AMOUNT:
            raise HTTPException(409, "Invalid price or order total exceeds the payment limit.")
        if not previous:
            remaining = stock.on_hand - held.get(product.id, 0)
            if remaining < qty:
                raise HTTPException(409, f"{product.product_name}: {remaining} available. Update your cart.")
            db.add(Reservation(order_id=str(order_id), product_id=product.id,
                               quantity=qty, expires_at=expiry, unit_price=price))
        image = next((i for i in product.images if i.is_primary), next(iter(product.images), None))
        items.append(dict(product_id=product.id, product_name=product.product_name,
                          product_image=image.image_url if image else None,
                          quantity=qty, price=str(price)))
    db.commit()
    return {"items": items, "expires_at": expiry.replace(tzinfo=timezone.utc)}


@router.post("/internal/reservations/{order_id}/{action}", dependencies=[Depends(require_service("ORDER"))])
def finish(order_id: UUID, action: str, db: Session = Depends(get_db)):
    if action not in ("confirm", "release"):
        raise HTTPException(400, "Invalid reservation action")
    rows = db.query(Reservation).filter_by(order_id=str(order_id)).order_by(
        Reservation.product_id).with_for_update().all()
    if not rows:
        if action == "release":
            return {"state": "release"}
        raise HTTPException(409, "No reservation")
    if rows[0].state == action:
        return {"state": action}
    if rows[0].state != "held":
        raise HTTPException(409, "Reservation already closed")
    if action == "confirm":
        stocks = db.query(Inventory).filter(Inventory.product_id.in_(
            [r.product_id for r in rows])).order_by(Inventory.product_id).with_for_update().all()
        for row, stock in zip(rows, stocks, strict=True):
            # A delayed payment can only claim units still free after expiry.
            if row.expires_at <= datetime.utcnow() and available(db, stock) < row.quantity:
                raise HTTPException(409, "Expired reservation requires payment review")
            stock.on_hand -= row.quantity
    for row in rows:
        row.state = action
    db.commit()
    return {"state": action}
