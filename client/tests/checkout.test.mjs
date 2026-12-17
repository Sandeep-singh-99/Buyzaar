import { test } from "node:test";
import assert from "node:assert/strict";
import { basketTotal, checkoutIdentity, finishCheckout } from "../src/lib/checkout.ts";

const entries = new Map();
Object.defineProperty(globalThis, "sessionStorage", { value: {
  getItem: key => entries.get(key) ?? null,
  setItem: (key, value) => entries.set(key, value),
  removeItem: key => entries.delete(key),
}});

test("retries reuse keys across item reordering and keep shipping details out of storage", async () => {
  const payload = {
    items: [{ product_id: "b", quantity: 1 }, { product_id: "a", quantity: 2 }],
    shipping_address: { city: "Mumbai" },
  };
  const first = await checkoutIdentity("a", payload);
  first.remember("order1");
  payload.items.reverse();
  assert.equal((await checkoutIdentity("a", payload)).key, first.key);
  assert.notEqual((await checkoutIdentity("b", payload)).key, first.key);
  assert.notEqual((await checkoutIdentity("a", { ...payload, shipping_address: {} })).key, first.key);
  assert.ok(!JSON.stringify([...entries]).includes("Mumbai"));
  finishCheckout("order1");
  const next = await checkoutIdentity("a", payload);
  assert.notEqual(next.key, first.key);
  finishCheckout("order1");
  assert.equal((await checkoutIdentity("a", payload)).key, next.key);
  next.discard();
  assert.notEqual((await checkoutIdentity("a", payload)).key, next.key);
});

test("sum paise for mixed prices and quantities", () => {
  assert.equal(basketTotal([
    { product: { sales_price: "1.01" }, quantity: 1 },
    { product: { sales_price: 0.10 }, quantity: 3 },
  ]), 1.31);
});
