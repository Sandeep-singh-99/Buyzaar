from datetime import datetime, timezone
from pydantic import BaseModel
from shared.internal import require_service
from app.model.cart import Purchase
from fastapi import Path, APIRouter, Depends, status, Request, Query, Form, HTTPException
from typing import List, Optional
from sqlalchemy.orm import Session
from fastapi.encoders import jsonable_encoder
import json
from shared.redis.client import get_redis
from shared.money import rupees
from shared.config import CACHE_TTL_CART
from app.db.db import get_db
from app.schema.cart_schema import CartItem, CartItemResponse, CartItemDeleteRequest
from app.model.cart import Cart
from shared.dependencies import get_current_user, TokenData
import httpx

router = APIRouter()

@router.post("/add-cart-item")
async def add_cart_item(
    cart_item: CartItem,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
):
    # VERIFY PRODUCT
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"http://product-service:8000/api/products/find-product/{cart_item.product_id}"
        )

    if response.status_code != 200:
        raise HTTPException(status_code=404, detail="Product not found")

    async with httpx.AsyncClient() as client:
        availability = await client.get(
            f"http://product-service:8000/api/products/availability/{cart_item.product_id}"
        )
    if availability.status_code != 200:
        raise HTTPException(503, "Could not check stock")

    # CHECK EXISTING ITEM
    existing_item = (
        db.query(Cart)
        .filter(
            Cart.user_id == current_user.user_id,
            Cart.product_id == cart_item.product_id,
        )
        .with_for_update().first()
    )

    remaining = availability.json()["available"]
    if (existing_item.quantity if existing_item else 0) + cart_item.quantity > remaining:
        raise HTTPException(409, f"Only {remaining} available, including items in your cart.")

    # UPDATE QUANTITY
    if existing_item:
        existing_item.quantity += cart_item.quantity
        db.commit()
        db.refresh(existing_item)
        
        # Invalidate user's cart cache
        get_redis().delete(f"cart:{current_user.user_id}")
        return {"message": "Cart updated", "cart": existing_item}

    # CREATE NEW ITEM
    new_cart_item = Cart(
        user_id=current_user.user_id,
        product_id=cart_item.product_id,
        quantity=cart_item.quantity,
        price=rupees(response.json()["sales_price"]),
    )

    db.add(new_cart_item)
    db.commit()
    db.refresh(new_cart_item)

    # Invalidate user's cart cache
    get_redis().delete(f"cart:{current_user.user_id}")

    return {"message": "Item added to cart", "cart": new_cart_item}


@router.get("/get-cart-items")
async def get_cart_items(
    db: Session = Depends(get_db), 
    current_user: TokenData = Depends(get_current_user)
):
    # 1. Check Redis Cache First
    cache_key = f"cart:{current_user.user_id}"
    cached_cart = get_redis().get(cache_key)
    
    if cached_cart:
        return json.loads(cached_cart)

    # 2. Database Fallback
    cart_items = db.query(Cart).filter(Cart.user_id == current_user.user_id).all()

    if not cart_items:
        response_data = {"total_items": 0, "total_price": 0, "products": []}
        get_redis().setex(cache_key, CACHE_TTL_CART, json.dumps(response_data))
        return response_data

    product_ids = [str(item.product_id) for item in cart_items]

    # FETCH PRODUCTS FROM PRODUCT SERVICE
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "http://product-service:8000/api/products/find-products", json=product_ids
        )

    if response.status_code != 200:
        raise HTTPException(status_code=500, detail="Failed to fetch products")

    products = response.json()["products"]

    # MAP PRODUCT ID -> PRODUCT
    product_map = {product["id"]: product for product in products}

    result = []
    total_price = 0

    for item in cart_items:
        product = product_map.get(str(item.product_id))

        if not product:
            continue

        unit_price = rupees(product["sales_price"])
        subtotal = item.quantity * unit_price
        total_price += subtotal

        result.append(
            {
                "cart_id": item.id,
                "product_id": item.product_id,
                "quantity": item.quantity,
                "price": unit_price,
                "subtotal": subtotal,
                "product": product,
            }
        )

    response_data = {
        "total_items": len(result), 
        "total_price": total_price, 
        "products": result
    }

    # 3. Save to Redis Cache
    get_redis().setex(cache_key, CACHE_TTL_CART, json.dumps(jsonable_encoder(response_data)))

    return response_data


@router.patch("/quantity/{product_id}/{quantity}")
def change_quantity(product_id: str, quantity: int = Path(ge=1), db: Session = Depends(get_db),
                    user: TokenData = Depends(get_current_user)):
    row = db.query(Cart).filter_by(user_id=user.user_id, product_id=product_id).with_for_update().first()
    if not row:
        raise HTTPException(404, "Cart item not found")
    if quantity > row.quantity:
        response = httpx.get(f"http://product-service:8000/api/products/availability/{product_id}")
        if not response.is_success or quantity > response.json()["available"]:
            raise HTTPException(409, "Insufficient stock")
    row.quantity = quantity
    db.commit()
    get_redis().delete(f"cart:{user.user_id}")
    return {"quantity": quantity}


@router.delete("/delete-cart-item/{product_id}")
async def delete_cart_item(
    product_id: str,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
):
    cart_item = (
        db.query(Cart)
        .filter(Cart.user_id == current_user.user_id, Cart.product_id == product_id)
        .first()
    )

    if not cart_item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    db.delete(cart_item)
    db.commit()

    # Invalidate user's cart cache
    get_redis().delete(f"cart:{current_user.user_id}")

    return {"message": "Cart item deleted"}


@router.delete("/clear-cart")
async def clear_cart(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user),
):
    db.query(Cart).filter(Cart.user_id == current_user.user_id).delete()
    db.commit()

    # Invalidate user's cart cache
    get_redis().delete(f"cart:{current_user.user_id}")

    return {"message": "Cart cleared"}


class PurchasedItems(BaseModel):
    user_id: str
    quantities: dict[str, int]
    created_at: datetime


internal = APIRouter(prefix="/internal", dependencies=[Depends(require_service("ORDER"))])


@internal.post("/purchases/{order_id}")
def apply_purchase(order_id: str, purchase: PurchasedItems, db: Session = Depends(get_db)):
    rows = db.query(Cart).filter(Cart.user_id == purchase.user_id,
        Cart.product_id.in_(purchase.quantities)).order_by(Cart.id).with_for_update().all()
    if not db.get(Purchase, order_id):
        cutoff = purchase.created_at.astimezone(timezone.utc).replace(tzinfo=None)
        remaining = purchase.quantities.copy()
        for row in rows:
            if datetime.fromisoformat(row.created_at) > cutoff:
                continue
            removed = min(remaining[row.product_id], row.quantity)
            remaining[row.product_id] -= removed
            row.quantity -= removed
            if row.quantity == 0:
                db.delete(row)
        db.add(Purchase(order_id=order_id))
        db.commit()
    get_redis().delete(f"cart:{purchase.user_id}")
    return {"applied": True}
