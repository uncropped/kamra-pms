import { useCallback, useEffect, useState } from "react"
import { Copy, Plus, Tags, Trash2 } from "lucide-react"

import { call, getCurrentProperty } from "../lib/api"
import { serverError } from "../lib/resource"
import { Badge } from "../components/ui/badge"
import { Button } from "../components/ui/button"
import { Card, CardContent, CardHeader } from "../components/ui/card"
import { cur, fmtAmount, useLocale } from "../lib/money"
import { t as translate, useUILanguage } from "../lib/i18n"
import {
  CHARGE_BY,
  getGroupContracts,
  type Allotment,
  type ContractExtra,
  type ContractMeal,
  type ContractRate,
  type GroupContract,
  type GroupContracts,
} from "../lib/groupContracts"

// The prices agreed with tour operators and companies, one table each. A
// group booked on a table is billed these prices; private prices never
// change them, and they never change private prices.

const PRICES = [
  ["double", "Double"], ["single", "Single"], ["triple", "Triple"], ["double_for_one", "Double for one"],
] as const
const DAYS = [
  ["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"],
] as const

const input = "w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm"
const blankRate: ContractRate = {
  start_date: "", end_date: "", days_of_week: "", double: 0, single: 0, triple: 0, double_for_one: 0,
}
const blank: GroupContract = {
  name: "", contract_name: "", company: null, disabled: 0, included_meal_plan: null,
  free_place_every: 0, terms: "", rates: [blankRate], meals: [], extras: [], allotments: [],
}
const blankAllotment: Allotment = {
  start_date: "", end_date: "", days_of_week: "", rooms: 0, release_days: 0, min_rooms: 0,
}

function toggleDay(days: string, day: string) {
  const on = new Set(days ? days.split(",") : DAYS.map(([d]) => d as string))
  if (on.has(day)) on.delete(day)
  else on.add(day)
  return on.size === 0 || on.size === 7 ? "" : DAYS.map(([d]) => d as string).filter((d) => on.has(d)).join(",")
}

function DayPicker({ value, onChange }: { value: string; onChange: (days: string) => void }) {
  return (
    <div className="flex gap-0.5">
      {DAYS.map(([d, l]) => {
        const on = !value || value.includes(d)
        return (
          <button key={d} type="button" aria-pressed={on} onClick={() => onChange(toggleDay(value, d))}
            className={`rounded px-1.5 py-1 text-xs ${on ? "bg-brand-600 text-white" : "bg-zinc-100 text-zinc-500"}`}>
            {translate(l)}
          </button>
        )
      })}
    </div>
  )
}

const dayLabel = (days: string) =>
  days ? DAYS.filter(([d]) => days.includes(d)).map(([, l]) => translate(l)).join(", ") : translate("Every night")

export default function GroupRates() {
  useUILanguage()
  useLocale()
  const [data, setData] = useState<GroupContracts | null>(null)
  const [edit, setEdit] = useState<GroupContract | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(() => {
    getGroupContracts().then(setData).catch((e) => setError(serverError(e)))
  }, [])
  useEffect(load, [load])

  async function run(fn: () => Promise<unknown>) {
    setBusy(true)
    setError(null)
    try {
      await fn()
      setEdit(null)
      load()
    } catch (e) {
      setError(serverError(e))
    } finally {
      setBusy(false)
    }
  }
  const save = (c: GroupContract) => run(() =>
    call("kamra.group_contracts.save_group_contract", {
      property: getCurrentProperty(), name: c.name || undefined, contract: c,
    }))
  const remove = (c: GroupContract) => {
    if (confirm(translate("Delete {v0}?", { v0: c.contract_name })))
      run(() => call("kamra.group_contracts.delete_group_contract", { name: c.name }))
  }
  const companyName = (id: string | null) => data?.companies.find((c) => c.name === id)?.company_name ?? id
  const money = (n: number) => (n ? `${cur()}${fmtAmount(n)}` : "–")

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
            <Tags className="size-5 text-brand-600" aria-hidden />{translate("Group rate tables")}
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-zinc-500">
            {translate("Fixed prices agreed with a tour operator or company. A group on a table is billed exactly these prices; seasons, demand, discounts and minimum stays don't apply. Rooms already booked keep their price when a table changes.")}
          </p>
        </div>
        {data?.can_edit && !edit && (
          <Button onClick={() => setEdit(blank)}><Plus className="size-4" />{translate("New table")}</Button>
        )}
      </header>

      {error && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{error}</div>}

      {edit && data ? (
        <Editor value={edit} data={data} busy={busy} onChange={setEdit} onSave={() => save(edit)}
          onCancel={() => { setEdit(null); setError(null) }} />
      ) : data?.contracts.length === 0 ? (
        <p className="py-10 text-center text-sm text-zinc-500">{translate("No group rate table yet.")}</p>
      ) : data?.contracts.map((c) => (
        <Card key={c.name}>
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-semibold">
                {c.contract_name}{" "}
                {!!c.disabled && <Badge tone="zinc">{translate("Disabled")}</Badge>}
              </h2>
              <p className="text-sm text-zinc-500">
                {[c.company && companyName(c.company),
                  c.free_place_every > 0 && translate("1 free single per {v0} paying guests", { v0: String(c.free_place_every) }),
                ].filter(Boolean).join(" · ")}
              </p>
            </div>
            {data.can_edit && (
              <div className="flex gap-2">
                <Button variant="outline" onClick={() => setEdit(c)}>{translate("Edit")}</Button>
                <Button variant="outline" onClick={() => setEdit({ ...c, name: "", contract_name: translate("{v0} (copy)", { v0: c.contract_name }) })}>
                  <Copy className="size-4" />{translate("Copy")}
                </Button>
                <Button variant="outline" disabled={busy} aria-label={translate("Delete {v0}", { v0: c.contract_name })} onClick={() => remove(c)}>
                  <Trash2 className="size-4" />
                </Button>
              </div>
            )}
          </CardHeader>
          <CardContent className="space-y-3 overflow-x-auto text-sm">
            <table className="w-full min-w-[36rem]">
              <thead>
                <tr className="text-left text-xs text-zinc-500">
                  <th className="py-1 pr-3 font-medium">{translate("First to last night")}</th>
                  <th className="py-1 pr-3 font-medium">{translate("Nights")}</th>
                  {PRICES.map(([f, l]) => <th key={f} className="py-1 pr-3 text-right font-medium">{translate(l)}</th>)}
                </tr>
              </thead>
              <tbody>
                {c.rates.map((r, i) => (
                  <tr key={i} className="border-t border-zinc-100">
                    <td className="py-1.5 pr-3 whitespace-nowrap">{r.start_date} → {r.end_date}</td>
                    <td className="py-1.5 pr-3">{dayLabel(r.days_of_week)}</td>
                    {PRICES.map(([f]) => <td key={f} className="py-1.5 pr-3 text-right tabular-nums">{money(r[f])}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
            {c.meals.length > 0 && (
              <p className="text-zinc-600">
                {translate("Meals per guest")}: {c.meals.map((m) => `${m.label} ${money(m.price_per_adult)}`).join(" · ")}
              </p>
            )}
            {c.extras.length > 0 && (
              <p className="text-zinc-600">
                {translate("Agreed extras")}: {c.extras.map((x) => `${x.label} ${money(x.price)} (${translate(x.charge_by)})`).join(" · ")}
              </p>
            )}
            {c.allotments.map((x, i) => (
              <p key={i} className="text-zinc-600">
                {translate("{v0} rooms kept, {v1} → {v2}, released {v3} days before.", {
                  v0: String(x.rooms), v1: x.start_date, v2: x.end_date, v3: String(x.release_days),
                })}{" "}
                {!c.disabled && <span className="text-zinc-500">{x.held_from
                  ? translate("Held now from {v0}.", { v0: x.held_from })
                  : translate("All released.")}</span>}
              </p>
            ))}
            {c.terms && <p className="whitespace-pre-line text-zinc-500">{c.terms}</p>}
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

function Editor({ value: c, data, busy, onChange, onSave, onCancel }: {
  value: GroupContract
  data: GroupContracts
  busy: boolean
  onChange: (c: GroupContract) => void
  onSave: () => void
  onCancel: () => void
}) {
  const set = (patch: Partial<GroupContract>) => onChange({ ...c, ...patch })
  const rate = (i: number, patch: Partial<ContractRate>) =>
    set({ rates: c.rates.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  const meal = (i: number, patch: Partial<ContractMeal>) =>
    set({ meals: c.meals.map((m, j) => (j === i ? { ...m, ...patch } : m)) })
  const extra = (i: number, patch: Partial<ContractExtra>) =>
    set({ extras: c.extras.map((x, j) => (j === i ? { ...x, ...patch } : x)) })
  const allot = (i: number, patch: Partial<Allotment>) =>
    set({ allotments: c.allotments.map((x, j) => (j === i ? { ...x, ...patch } : x)) })
  const planName = (p: { label: string | null; code: string }) => p.label || p.code
  const label = "mb-1 block text-sm font-medium text-zinc-600"

  return (
    <Card>
      <CardContent className="space-y-6 pt-5">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label><span className={label}>{translate("Name")}</span>
            <input className={input} value={c.contract_name} onChange={(e) => set({ contract_name: e.target.value })} /></label>
          <label><span className={label}>{translate("Company")}</span>
            <select className={input} value={c.company ?? ""} onChange={(e) => set({ company: e.target.value || null })}>
              <option value="">{translate("Any: chosen on the group")}</option>
              {data.companies.map((x) => <option key={x.name} value={x.name}>{x.company_name}</option>)}
            </select></label>
          <label><span className={label}>{translate("Meals already in the price")}</span>
            <select className={input} value={c.included_meal_plan ?? ""} onChange={(e) => set({ included_meal_plan: e.target.value || null })}>
              <option value="">{translate("None")}</option>
              {data.meal_plans.map((x) => <option key={x.name} value={x.name}>{planName(x)}</option>)}
            </select></label>
          <label><span className={label}>{translate("Paying guests per free single")}</span>
            <input type="number" min={0} className={input} value={c.free_place_every || ""} placeholder={translate("No free places")}
              onChange={(e) => set({ free_place_every: Number(e.target.value) || 0 })} /></label>
        </div>

        <section>
          <h3 className="mb-1 font-semibold">{translate("Prices per room and night")}</h3>
          <p className="mb-2 text-xs text-zinc-500">
            {translate("As shown to guests, for the whole room. Leave a price empty when it isn't agreed: Kamra then refuses the booking instead of guessing.")}
          </p>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[60rem]">
              <thead>
                <tr className="text-left text-xs text-zinc-500">
                  <th className="py-1 pr-2 font-medium">{translate("First night")}</th>
                  <th className="py-1 pr-2 font-medium">{translate("Last night")}</th>
                  <th className="py-1 pr-2 font-medium">{translate("Nights")}</th>
                  {PRICES.map(([f, l]) => <th key={f} className="py-1 pr-2 font-medium">{translate(l)}</th>)}
                  <th />
                </tr>
              </thead>
              <tbody>
                {c.rates.map((r, i) => (
                  <tr key={i} className="border-t border-zinc-100">
                    <td className="py-1.5 pr-2"><input type="date" className={input} aria-label={translate("First night")} value={r.start_date}
                      onChange={(e) => rate(i, { start_date: e.target.value })} /></td>
                    <td className="py-1.5 pr-2"><input type="date" className={input} aria-label={translate("Last night")} value={r.end_date}
                      onChange={(e) => rate(i, { end_date: e.target.value })} /></td>
                    <td className="py-1.5 pr-2">
                      <DayPicker value={r.days_of_week} onChange={(days_of_week) => rate(i, { days_of_week })} />
                    </td>
                    {PRICES.map(([f, l]) => (
                      <td key={f} className="py-1.5 pr-2"><input type="number" min={0} step="any" className={`${input} min-w-20`} aria-label={translate(l)}
                        value={r[f] || ""} onChange={(e) => rate(i, { [f]: Number(e.target.value) || 0 })} /></td>
                    ))}
                    <td className="py-1.5 text-right whitespace-nowrap">
                      <button type="button" aria-label={translate("Copy row")} className="p-1 text-zinc-400 hover:text-zinc-700"
                        onClick={() => set({ rates: [...c.rates.slice(0, i + 1), { ...r }, ...c.rates.slice(i + 1)] })}><Copy className="size-4" /></button>
                      <button type="button" aria-label={translate("Remove row")} className="p-1 text-zinc-400 hover:text-rose-500"
                        onClick={() => set({ rates: c.rates.filter((_, j) => j !== i) })}><Trash2 className="size-4" /></button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Button variant="outline" className="mt-2" onClick={() => set({ rates: [...c.rates, blankRate] })}>
            <Plus className="size-4" />{translate("Add period")}
          </Button>
        </section>

        <section>
          <h3 className="mb-1 font-semibold">{translate("Meals on top, per guest")}</h3>
          {c.meals.map((m, i) => (
            <div key={i} className="mt-2 flex flex-wrap items-center gap-2">
              <input className={`${input} max-w-52`} aria-label={translate("Meal")} placeholder={translate("e.g. Dinner, 3 courses")} value={m.label}
                onChange={(e) => meal(i, { label: e.target.value })} />
              <select className={`${input} max-w-52`} aria-label={translate("Billed as")} value={m.meal_plan} onChange={(e) => meal(i, { meal_plan: e.target.value })}>
                <option value="">{translate("Billed as…")}</option>
                {data.meal_plans.map((x) => <option key={x.name} value={x.name}>{planName(x)}</option>)}
              </select>
              <input type="number" min={0} step="any" className={`${input} max-w-28`} aria-label={translate("Price per adult")} placeholder={translate("Adult")}
                value={m.price_per_adult || ""} onChange={(e) => meal(i, { price_per_adult: Number(e.target.value) || 0 })} />
              <input type="number" min={0} step="any" className={`${input} max-w-28`} aria-label={translate("Price per child")} placeholder={translate("Child")}
                value={m.price_per_child || ""} onChange={(e) => meal(i, { price_per_child: Number(e.target.value) || 0 })} />
              <button type="button" aria-label={translate("Remove meal")} className="p-1 text-zinc-400 hover:text-rose-500"
                onClick={() => set({ meals: c.meals.filter((_, j) => j !== i) })}><Trash2 className="size-4" /></button>
            </div>
          ))}
          <Button variant="outline" className="mt-2"
            onClick={() => set({ meals: [...c.meals, { label: "", meal_plan: "", price_per_adult: 0, price_per_child: 0 }] })}>
            <Plus className="size-4" />{translate("Add meal")}
          </Button>
        </section>

        <section>
          <h3 className="mb-1 font-semibold">{translate("Agreed extras")}</h3>
          <p className="mb-2 text-xs text-zinc-500">
            {translate("From your Extras list, at this operator's price. The desk ticks the ones a group takes; they go on the group bill on its last night.")}
          </p>
          {c.extras.map((x, i) => (
            <div key={i} className="mt-2 flex flex-wrap items-center gap-2">
              <select className={`${input} max-w-64`} aria-label={translate("Extra")} value={x.experience}
                onChange={(e) => extra(i, { experience: e.target.value, price: x.price || (data.extras.find((y) => y.name === e.target.value)?.price ?? 0) })}>
                <option value="">{translate("Choose an extra…")}</option>
                {data.extras.map((y) => <option key={y.name} value={y.name}>{y.experience_name}</option>)}
              </select>
              <select className={`${input} max-w-52`} aria-label={translate("Charged per")} value={x.charge_by} onChange={(e) => extra(i, { charge_by: e.target.value })}>
                {CHARGE_BY.map((y) => <option key={y} value={y}>{translate(y)}</option>)}
              </select>
              <input type="number" min={0} step="any" className={`${input} max-w-28`} aria-label={translate("Price")} placeholder={translate("Price")}
                value={x.price || ""} onChange={(e) => extra(i, { price: Number(e.target.value) || 0 })} />
              <button type="button" aria-label={translate("Remove extra")} className="p-1 text-zinc-400 hover:text-rose-500"
                onClick={() => set({ extras: c.extras.filter((_, j) => j !== i) })}><Trash2 className="size-4" /></button>
            </div>
          ))}
          <Button variant="outline" className="mt-2"
            onClick={() => set({ extras: [...c.extras, { experience: "", charge_by: CHARGE_BY[0], price: 0 }] })}>
            <Plus className="size-4" />{translate("Add extra")}
          </Button>
        </section>

        <section>
          <h3 className="mb-1 font-semibold">{translate("Rooms kept for them (allotment)")}</h3>
          <p className="mb-2 max-w-3xl text-xs text-zinc-500">
            {translate("Kamra keeps these rooms off the desk, the booking page and the channels every night, less what the operator has booked, the cheapest rooms first. They go back on sale by themselves on the release day. If fewer are left than the smallest group, they are sold at once.")}
          </p>
          {c.allotments.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[56rem]">
                <thead>
                  <tr className="text-left text-xs text-zinc-500">
                    {["First night", "Last night", "Nights", "Rooms kept per night", "Released, days before", "Smallest group, rooms"].map((h) => (
                      <th key={h} className="py-1 pr-2 font-medium">{translate(h)}</th>
                    ))}
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {c.allotments.map((x, i) => (
                    <tr key={i} className="border-t border-zinc-100">
                      <td className="py-1.5 pr-2"><input type="date" className={input} aria-label={translate("First night")} value={x.start_date}
                        onChange={(e) => allot(i, { start_date: e.target.value })} /></td>
                      <td className="py-1.5 pr-2"><input type="date" className={input} aria-label={translate("Last night")} value={x.end_date}
                        onChange={(e) => allot(i, { end_date: e.target.value })} /></td>
                      <td className="py-1.5 pr-2"><DayPicker value={x.days_of_week} onChange={(days_of_week) => allot(i, { days_of_week })} /></td>
                      {([["rooms", "Rooms kept per night"], ["release_days", "Released, days before"], ["min_rooms", "Smallest group, rooms"]] as const).map(([f, l]) => (
                        <td key={f} className="py-1.5 pr-2"><input type="number" min={0} step={1} className={`${input} min-w-20`} aria-label={translate(l)}
                          value={x[f] || ""} onChange={(e) => allot(i, { [f]: Number(e.target.value) || 0 })} /></td>
                      ))}
                      <td className="py-1.5 text-right">
                        <button type="button" aria-label={translate("Remove row")} className="p-1 text-zinc-400 hover:text-rose-500"
                          onClick={() => set({ allotments: c.allotments.filter((_, j) => j !== i) })}><Trash2 className="size-4" /></button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Button variant="outline" className="mt-2" onClick={() => set({ allotments: [...c.allotments, blankAllotment] })}>
            <Plus className="size-4" />{translate("Add allotment")}
          </Button>
        </section>

        <label className="block"><span className={label}>{translate("Terms")}</span>
          <textarea className={`${input} h-28`} value={c.terms} onChange={(e) => set({ terms: e.target.value })}
            placeholder={translate("Cancellation and other terms. For the desk to read; Kamra does not act on them.")} /></label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={!!c.disabled} onChange={(e) => set({ disabled: e.target.checked ? 1 : 0 })} />
          {translate("Disabled: new groups can't take it")}
        </label>
        <div className="flex gap-2">
          <Button disabled={busy || !c.contract_name.trim()} onClick={onSave}>{translate("Save")}</Button>
          <Button variant="outline" disabled={busy} onClick={onCancel}>{translate("Cancel")}</Button>
        </div>
      </CardContent>
    </Card>
  )
}
