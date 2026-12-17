from uuid import uuid4

from sqlalchemy.dialects.postgresql import insert

from app.model.order import Checkout, Order


def claim(db, user_id, key, fingerprint):
    # Commit the ID first. If Product times out after reserving, retries use that same hold.
    db.execute(insert(Checkout).values(user_id=user_id, key=key, fingerprint=fingerprint,
                                      order_id=str(uuid4())).on_conflict_do_nothing(
        index_elements=[Checkout.user_id, Checkout.key]))
    db.commit()
    return lock_checkout(db, user_id, key)


def lock_checkout(db, user_id, key):
    return db.query(Checkout).filter_by(user_id=user_id, key=key).with_for_update().one()


def lock_order(db, order_id):
    return db.query(Order).filter_by(id=order_id).with_for_update().one_or_none()
