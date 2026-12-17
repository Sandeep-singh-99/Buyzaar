import { Package } from "lucide-react";
import type { Inventory } from "@/api/productApi";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

interface Props {
  value: string;
  onChange: (value: string) => void;
  inventory?: Inventory;
}

export function InventoryField({ value, onChange, inventory }: Props) {
  const reserved = inventory?.reserved ?? 0;
  const units = Number(value);
  const valid = value !== "" && Number.isInteger(units) && units >= reserved && units <= 2147483647;

  return (
    <fieldset className="rounded-lg border bg-muted/25 p-4 md:col-span-2">
      <legend className="px-1 text-sm font-semibold">
        <Package className="mr-2 inline size-4" aria-hidden />Inventory
      </legend>
      <div className="flex flex-wrap items-end gap-x-8 gap-y-3">
        <div className="min-w-36 flex-1 space-y-2">
          <Label htmlFor="stock">{inventory ? "Total on hand" : "Starting quantity"}</Label>
          <Input id="stock" name="stock" type="number" inputMode="numeric" required
            min={reserved} max={2147483647} step={1} value={value}
            aria-describedby="stock-hint" onChange={event => onChange(event.target.value)}
            className="bg-background tabular-nums" />
        </div>
        <dl className="flex gap-6 text-sm tabular-nums" aria-live="polite">
          {inventory && (
            <div>
              <dt className="text-muted-foreground">Reserved</dt>
              <dd className="text-lg font-semibold">{reserved}</dd>
            </div>
          )}
          <div>
            <dt className="text-muted-foreground">Available after save</dt>
            <dd className="text-lg font-semibold">{valid ? units - reserved : "—"}</dd>
          </div>
        </dl>
      </div>
      <p id="stock-hint" className="mt-2 text-xs text-muted-foreground">
        {!valid ? "Enter a whole number from " + reserved + " to 2,147,483,647." :
          inventory ? "Current total: " + inventory.on_hand + " units. Include reserved units in the new total." :
          "Enter 0 to list this product as out of stock."}
      </p>
    </fieldset>
  );
}
