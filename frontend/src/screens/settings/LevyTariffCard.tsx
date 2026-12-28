import { useCallback, useEffect, useState } from "react"
import { Trash2 } from "lucide-react"

import { Button } from "../../components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/card"
import { call } from "../../lib/api"
import { useT } from "../../lib/i18n"
import { cur } from "../../lib/money"
import { serverError } from "../../lib/resource"
import { inputCls } from "./ModulePage"

/** The guest levy tariff: what each age pays per night to the municipality
 *  (Kurtaxe) and the canton, and from when. Nights already charged keep the
 *  amounts they were charged at. */

interface Row {
  category: string
  from_age: number | string
  to_age: number | string
  municipal_amount: number | string
  cantonal_amount: number | string
  bill_label: string | null
  effective_from: string
}

interface Tariff {
  by_age: boolean
  rows: Row[]
  presets: { id: string; label: string }[]
}

export function LevyTariffCard({ property, canEdit, onChanged }: {
  property: string
  canEdit: boolean
  onChanged: () => void
}) {
  const { t } = useT()
  const [tariff, setTariff] = useState<Tariff | null>(null)
  const [rows, setRows] = useState<Row[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const show = useCallback((x: Tariff) => {
    setTariff(x)
    setRows(null)
  }, [])
  useEffect(() => {
    setErr(null)
    call<Tariff>("kamra.guest_levies.levy_tariff", { property }).then(show)
      .catch((e) => setErr(serverError(e)))
  }, [property, show])

  async function send(method: string, args: Record<string, unknown>) {
    setBusy(true)
    setErr(null)
    try {
      show(await call<Tariff>(`kamra.guest_levies.${method}`, { property, ...args }))
      onChanged()
    } catch (e) {
      setErr(serverError(e))
    } finally {
      setBusy(false)
    }
  }

  // a country with no tariff to offer sees the card once it charges by age
  if (!tariff || (!tariff.by_age && !tariff.rows.length && !tariff.presets.length)) return null
  const shown = rows ?? tariff.rows
  const set = (i: number, patch: Partial<Row>) =>
    setRows(shown.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  const columns: [keyof Row, string, string][] = [
    ["category", t("Category"), "text"],
    ["from_age", t("From age"), "number"],
    ["to_age", t("To age"), "number"],
    ["municipal_amount", t("Municipal levy ({cur})", { cur: cur().trim() }), "number"],
    ["cantonal_amount", t("Cantonal levy ({cur})", { cur: cur().trim() }), "number"],
    ["bill_label", t("Shown on the bill as"), "text"],
    ["effective_from", t("Applies from"), "date"],
  ]

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{t("Guest levy tariff")}</CardTitle>
          <p className="mt-0.5 text-xs text-zinc-500">
            {t("Per person and night, by age on arrival. For a new tariff, add rows with its start date and keep the old ones. Nights already charged never change.")}
          </p>
        </div>
        {canEdit && tariff.presets.map((p) => (
          <Button key={p.id} variant="outline" className="shrink-0" disabled={busy}
            onClick={() => void send("apply_levy_preset", { preset: p.id })}>
            {t("Load {name}", { name: p.label })}
          </Button>
        ))}
      </CardHeader>
      <CardContent>
        {err && <p className="mb-2 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700">{err}</p>}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[52rem] text-sm">
            <thead>
              <tr className="text-start text-xs text-zinc-500">
                {columns.map(([key, label]) => (
                  <th key={key} className="pb-2 pe-2 text-start font-medium">{label}</th>
                ))}
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <tr key={i}>
                  {columns.map(([key, label, type]) => (
                    <td key={key} className="pb-2 pe-2">
                      <input
                        type={type}
                        step="any"
                        min={type === "number" ? 0 : undefined}
                        aria-label={label}
                        className={inputCls}
                        disabled={!canEdit || busy}
                        value={r[key] ?? ""}
                        onChange={(e) => set(i, { [key]: e.target.value })}
                      />
                    </td>
                  ))}
                  <td className="pb-2">
                    {canEdit && (
                      <button type="button" aria-label={t("Remove")} disabled={busy}
                        className="p-1 text-zinc-400 hover:text-rose-600"
                        onClick={() => setRows(shown.filter((_, j) => j !== i))}>
                        <Trash2 className="size-4" aria-hidden />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {canEdit && (
          <div className="mt-2 flex flex-wrap gap-2">
            <Button variant="outline" disabled={busy}
              onClick={() => setRows([...shown, {
                category: "", from_age: "", to_age: "", municipal_amount: 0, cantonal_amount: 0,
                bill_label: "", effective_from: shown[shown.length - 1]?.effective_from ?? "",
              }])}>
              {t("Add row")}
            </Button>
            {rows && (
              <>
                <Button disabled={busy} onClick={() => void send("save_levy_tariff", { rows })}>
                  {busy ? t("Saving…") : t("Save changes")}
                </Button>
                <Button variant="outline" disabled={busy} onClick={() => setRows(null)}>{t("Discard")}</Button>
              </>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
