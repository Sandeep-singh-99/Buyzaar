import type { IOrderCreatePayload } from "../types/order";
import type { ICartItem } from "../types/product";

// Catalog prices have two decimal places. Sum integer paise before display.
export function linePaise(item: ICartItem): number {
  return Math.round(Number(item.product.sales_price ?? item.product.price) * 100) * item.quantity;
}

export function basketTotal(items: ICartItem[]): number {
  return items.reduce((sum, item) => sum + linePaise(item), 0) / 100;
}

const prefix = "buyzaar:checkout:";

// Persist no address or payment session. Retries in this tab survive a refresh.
export async function checkoutIdentity(userId: string, payload: IOrderCreatePayload) {
  if (!crypto.subtle || !crypto.randomUUID) {
    throw new Error("Open the storefront over HTTPS or localhost to check out.");
  }
  const items = [...payload.items].sort((a, b) => a.product_id.localeCompare(b.product_id));
  const bytes = new TextEncoder().encode(JSON.stringify([userId, items, payload.shipping_address]));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const slot = prefix + Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  const key = sessionStorage.getItem(slot) ?? crypto.randomUUID();
  sessionStorage.setItem(slot, key);
  return {
    key,
    remember(orderId: string) {
      sessionStorage.setItem(prefix + orderId, slot + ":" + key);
    },
    discard() {
      if (sessionStorage.getItem(slot) === key) sessionStorage.removeItem(slot);
    },
  };
}

export function finishCheckout(orderId: string) {
  const saved = sessionStorage.getItem(prefix + orderId);
  if (!saved?.startsWith(prefix)) return;
  const separator = saved.lastIndexOf(":");
  const slot = saved.slice(0, separator);
  if (sessionStorage.getItem(slot) === saved.slice(separator + 1)) sessionStorage.removeItem(slot);
  sessionStorage.removeItem(prefix + orderId);
}
