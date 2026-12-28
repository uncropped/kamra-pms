import { useCallback, useEffect, useState } from "react"
import { Download, Landmark } from "lucide-react"

import { call, getCurrentProperty } from "../lib/api"
import { serverError } from "../lib/resource"
import { Button } from "../components/ui/button"
import { Card, CardContent, CardHeader } from "../components/ui/card"
import { fmtMoney, taxLabel, useLocale } from "../lib/money"
import { t as translate, useUILanguage } from "../lib/i18n"
import { downloadCsv } from "../lib/csv"

// What the posted nights owe the municipality (Kurtaxe) and the canton,
// from kamra.guest_levies.levy_declaration.

interface Night {
  date?: string
  adult: number
  child: number
  free: number
  ages_assumed: number
  municipal_due: number
  cantonal_due: number
  cantonal_in_price: number
}
interface Declaration {
  by_age: boolean
  levy_label: string
  cantonal_label: string
  nights: Night[]
  totals: Night
  billed_to_guests: number
}

const iso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`

function month(offset: number): [string, string] {
  const now = new Date()
  return [iso(new Date(now.getFullYear(), now.getMonth() + offset, 1)),
    iso(new Date(now.getFullYear(), now.getMonth() + offset + 1, 0))]
}

const input = "rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm"

export default function GuestLevies() {
  useUILanguage()
  useLocale()
  const [range, setRange] = useState<[string, string]>(() => month(0))
  const [data, setData] = useState<Declaration | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    setError(null)
    call<Declaration>("kamra.guest_levies.levy_declaration", {
      property: getCurrentProperty(), from_date: range[0], to_date: range[1],
    })
      .then(setData)
      .catch((e) => setError(serverError(e)))
  }, [range])
  useEffect(load, [load])

  const heads = data
    ? [translate("Night"), translate("Adults"), translate("Children paying"), translate("Children free"), data.levy_label, data.cantonal_label]
    : []
  const cells = (n: Night) => [n.adult, n.child, n.free, n.municipal_due, n.cantonal_due]

  return (
    <div className="space-y-5">
      <header className="flex items-center gap-2">
        <Landmark className="size-5 text-brand-600" aria-hidden />
        <h1 className="text-xl font-semibold tracking-tight">{translate("Guest levies")}</h1>
      </header>
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" onClick={() => setRange(month(0))}>{translate("This month")}</Button>
            <Button variant="outline" onClick={() => setRange(month(-1))}>{translate("Last month")}</Button>
            <input type="date" className={input} value={range[0]} aria-label={translate("From")} onChange={(e) => setRange([e.target.value, range[1]])} />
            <span className="text-xs text-zinc-400">{translate("to")}</span>
            <input type="date" className={input} value={range[1]} aria-label={translate("To")} onChange={(e) => setRange([range[0], e.target.value])} />
          </div>
          <Button
            disabled={!data?.nights.length}
            onClick={() => data && downloadCsv(`guest-levies-${range[0]}-to-${range[1]}`, heads,
              [...data.nights.map((n) => [n.date, ...cells(n)]), [translate("Total"), ...cells(data.totals)]])}
          >
            <Download className="size-4" aria-hidden />{translate("Download CSV")}
          </Button>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          {error ? <p className="text-rose-600">{translate(error)}</p> : null}
          {data && !data.nights.length ? (
            <p className="py-6 text-center text-zinc-400">
              {translate(data.by_age ? "No nights posted in this period." : "This property does not charge its levy by guest age.")}
            </p>
          ) : null}
          {data?.nights.length ? (
            <>
              <div className="overflow-x-auto">
                <table className="w-full tabular-nums">
                  <thead>
                    <tr className="border-b border-zinc-200 text-xs font-medium text-zinc-500">
                      {heads.map((h, i) => <th key={h} className={`px-3 py-2 ${i ? "text-end" : "text-start"}`}>{h}</th>)}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100">
                    {[...data.nights, data.totals].map((n) => (
                      <tr key={n.date ?? "total"} className={n.date ? "" : "font-semibold"}>
                        <td className="px-3 py-2">{n.date ?? translate("Total")}</td>
                        {[n.adult, n.child, n.free].map((v, i) => <td key={i} className="px-3 py-2 text-end">{v}</td>)}
                        <td className="px-3 py-2 text-end">{fmtMoney(n.municipal_due)}</td>
                        <td className="px-3 py-2 text-end">{fmtMoney(n.cantonal_due)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p>{translate("Levies charged to guests as their own lines: {amount}", { amount: fmtMoney(data.billed_to_guests) })}</p>
              {data.totals.cantonal_in_price > 0 ? (
                <p>
                  {translate("{levy}: {amount} is paid out of the room price. Its {tax} is part of the room's, and the profit and loss shows it as a cost.", {
                    levy: data.cantonal_label, amount: fmtMoney(data.totals.cantonal_in_price), tax: taxLabel(),
                  })}
                </p>
              ) : null}
              {data.totals.ages_assumed > 0 ? (
                <p className="text-amber-700">{translate("Guest nights with an assumed age: {n}. Confirm the ages before you declare.", { n: data.totals.ages_assumed })}</p>
              ) : null}
            </>
          ) : null}
        </CardContent>
      </Card>
    </div>
  )
}
