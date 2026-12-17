import { linePaise } from "@/lib/checkout";
import { Link } from "react-router-dom";
import { Trash2 } from "lucide-react";
import type { ICartItem } from "@/types/product";
import { useAvailability } from "@/api/productApi";
import { useChangeQuantity, useDeleteCartItem } from "@/api/cartApi";
import { QuantitySelector } from "./QuantitySelector";
import { Button } from "./ui/button";

export function CartItemCard({ item }: { item: ICartItem }) {
  const { product, quantity } = item;

  const { mutate: deleteItem, isPending: isDeleting } = useDeleteCartItem();

  const { data: available } = useAvailability(product.id);
  const change = useChangeQuantity(product.id);

  const handleRemove = () => {
    deleteItem(product.id);
  };

  const imageUrl =
    product.image?.url || product.images?.[0]?.url || "/placeholder.png";

  return (
    <div className="flex gap-4 py-4 border-b border-border last:border-0">
      <Link to={`/products/${product.id}`} className="shrink-0">
        <div className="w-24 h-24 sm:w-32 sm:h-32 bg-muted/20 rounded-md overflow-hidden">
          <img
            src={imageUrl}
            alt={product.name}
            className="w-full h-full object-cover"
          />
        </div>
      </Link>

      <div className="flex flex-col flex-grow justify-between py-1">
        <div className="flex justify-between items-start gap-4">
          <div>
            <div className="text-xs text-muted-foreground uppercase tracking-wider mb-1">
              {product.category}
            </div>
            <Link to={`/products/${product.id}`}>
              <h3 className="font-semibold text-base sm:text-lg line-clamp-2 hover:text-violet-500 transition-colors">
                {product.name}
              </h3>
            </Link>
          </div>
          <div className="text-right">
            <div className="font-bold text-lg sm:text-xl">
              {Number(product.sales_price).toLocaleString("en-IN", {
                style: "currency",
                currency: "INR",
              })}
            </div>
            {product.sales_price &&
              product.price &&
              product.sales_price < product.price && (
                <div className="text-sm text-muted-foreground line-through">
                  {Number(product.price).toLocaleString("en-IN", {
                    style: "currency",
                    currency: "INR",
                  })}
                </div>
              )}
          </div>
        </div>

        <div className="flex justify-between items-end mt-4">
          <QuantitySelector
            quantity={quantity}
            min={change.isPending ? quantity : 1}
            max={change.isPending ? quantity : available ?? quantity}
            onChange={(next) => change.mutate(next)}
          />
          {available !== undefined && quantity > available && (
            <span className="text-xs text-destructive">{available} available</span>
          )}

          <div className="flex items-center gap-4">
            <span className="font-semibold hidden sm:inline-block">
              Total:{" "}
              {(linePaise(item) / 100).toLocaleString("en-IN", {
                style: "currency",
                currency: "INR",
              })}
            </span>
            <Button
              variant="ghost"
              size="icon"
              className="text-muted-foreground hover:text-destructive hover:bg-destructive/10"
              onClick={handleRemove}
              disabled={isDeleting}
            >
              <Trash2
                className={`h-5 w-5 ${isDeleting ? "animate-pulse" : ""}`}
              />
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
