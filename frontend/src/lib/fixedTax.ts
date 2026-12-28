// The tax rate the server puts on a charge whatever the desk picks: food at the
// food rate, and in Switzerland parking, an extra bed or a broken lamp each at
// the rate the law sets. Asked of the server, so the form shows what is billed.

import { useEffect, useState } from "react"
import { call } from "./api"

export type TaxedCharge = {
  property?: string | null
  charge_type: string
  description: string
  is_alcohol?: boolean
  has_stay: boolean
}

const known = new Map<string, number | null>()

/** One rate per charge: a number where the server sets it, null where the
 *  picked rate counts, undefined until the server has answered. */
export function useFixedTax(charges: TaxedCharge[]): (number | null | undefined)[] {
  const [, redraw] = useState(0)
  const keys = charges.map((c) => JSON.stringify([
    c.property ?? "", c.charge_type, c.description.trim().toLowerCase(), !!c.is_alcohol, c.has_stay]))
  const all = keys.join("\n")
  useEffect(() => {
    let live = true
    const timer = setTimeout(() => {
      for (const key of new Set(all.split("\n"))) {
        const [property, charge_type, description, alcohol, stay] = JSON.parse(key || "[]")
        if (!property || known.has(key)) continue
        call<{ rate: number | null }>("kamra.api.fixed_charge_tax", {
          property, charge_type, description, is_alcohol: alcohol ? 1 : 0, has_stay: stay ? 1 : 0,
        }).then((r) => {
          known.set(key, r.rate)
          if (live) redraw((n) => n + 1)
        }).catch(() => undefined) // the server still sets the rate when it is posted
      }
    }, 250)
    return () => { live = false; clearTimeout(timer) }
  }, [all])
  return keys.map((k) => known.get(k))
}
