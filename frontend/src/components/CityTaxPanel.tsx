import { useRef, useState } from "react"
import { Link } from "react-router-dom"

import { call, newIdempotencyKey } from "../lib/api"
import { cardProblem, isCard } from "../lib/cardNetwork"
import { changeGroupMode, groupPaymentDetails, type GroupPayment } from "../lib/groupPayment"
import { t } from "../lib/i18n"
import { cur, fmtAmount, useLocale } from "../lib/money"
import { isCash } from "../lib/splitPayment"
import { CardNetworkPicker } from "./CardNetworkPicker"
import { Button } from "./ui/button"

/** What a tour pays in city tax on its own bill (kamra.group_tax.state) */
export interface CityTax {
  folio: string | null
  status: string | null
  /** the whole stay of the rooms with a guest */
  expected: number
  paid: number
  due: number
  guests: number
  rooms: number
}

const money = (n: number) => `${cur()}${fmtAmount(n)}`
const field = "rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm"

/** The city tax of a tour, paid at the hotel by the tour guide: what it
 *  comes to, and one step to take it. `act` runs a payment as the group
 *  screen does (cashier PIN, reload, errors). */
export default function CityTaxPanel({ group, tax, busy, act, onDone }: {
  group: string
  tax: CityTax
  busy: boolean
  act: (fn: () => Promise<unknown>, money?: boolean) => Promise<void>
  onDone: (notice: string) => void
}) {
  const modes = useLocale().payment_modes
  const key = useRef(newIdempotencyKey())
  const [pay, setPay] = useState<GroupPayment | null>(null)
  const start = () => setPay({ mode: modes.find(isCash) ?? modes[0] ?? "Cash", amount: String(tax.due) })
  const collect = (p: GroupPayment) => act(async () => {
    const out = await call<{ paid: number }>("kamra.group_tax.collect_city_tax", {
      group_booking: group, mode: p.mode, amount: Number(p.amount) || null,
      idempotency_key: key.current, ...groupPaymentDetails(p),
    })
    key.current = newIdempotencyKey()
    setPay(null)
    onDone(t("City tax of {v0} received.", { v0: money(out.paid) }))
  }, true)

  return (
    <div className="space-y-2 rounded-lg border border-zinc-200 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <span className="font-medium">{t("City tax, paid by the tour guide")}</span>
        <span>
          {tax.due > 0.004
            ? t("{v0} to pay", { v0: money(tax.due) })
            : tax.due < -0.004
              ? t("{v0} paid too much: refund it on the bill", { v0: money(-tax.due) })
              : tax.expected > 0 ? t("Paid: {v0}", { v0: money(tax.paid) }) : t("Nothing to pay yet")}
        </span>
        {tax.folio && (
          <Link to={`/billing/${encodeURIComponent(tax.folio)}`} className="font-medium text-brand-700 hover:underline">
            {t("Open city tax bill")}
          </Link>
        )}
        {!pay && tax.due > 0.004 && <Button disabled={busy} onClick={start}>{t("Take city tax")}</Button>}
      </div>
      <p className="text-xs text-zinc-500">
        {t("For the {v0} guests in {v1} named rooms, whole stay. It is not on the operator's bill.", { v0: String(tax.guests), v1: String(tax.rooms) })}
      </p>
      {pay && (
        <div className="flex flex-wrap items-center gap-2">
          <input type="number" min={0} step="0.05" aria-label={t("Amount")} className={`${field} w-28`}
            value={pay.amount} onChange={(e) => setPay({ ...pay, amount: e.target.value })} />
          <select aria-label={t("Payment mode")} className={field} value={pay.mode}
            onChange={(e) => setPay(changeGroupMode(pay, e.target.value))}>
            {modes.map((m) => <option key={m} value={m}>{t(m)}</option>)}
          </select>
          {isCard(pay.mode) && (
            <div className="basis-full">
              <CardNetworkPicker network={pay.network} last4={pay.last4} onChange={(patch) => setPay({ ...pay, ...patch })} />
            </div>
          )}
          <Button disabled={busy || !(Number(pay.amount) > 0) || !!cardProblem(pay.mode, pay.network, pay.last4)}
            onClick={() => collect(pay)}>{t("Receive")}</Button>
          <Button variant="outline" onClick={() => setPay(null)}>{t("Cancel")}</Button>
        </div>
      )}
    </div>
  )
}
