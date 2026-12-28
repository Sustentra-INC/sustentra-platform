import { useState } from "react";

/** The Unit box of an add form: the chosen field's unit (`null`: it has none) until the reviewer types one. With no
 *  field to choose from (the demo's free name), the selected value's unit. */
export function useUnitBox(chosen: { unit?: string | null } | undefined, fallback = "") {
  const [typed, setTyped] = useState<string | null>(null);
  const current = chosen ? chosen.unit ?? "" : fallback;
  const unit = typed ?? current;
  return {
    unit,
    setUnit: setTyped,
    edited: unit !== current,
    missing: typeof chosen?.unit === "string" && !unit.trim(),
    // A box left empty goes back to following the field.
    fieldPicked: () => setTyped((was) => (was?.trim() ? was : null)),
  };
}
