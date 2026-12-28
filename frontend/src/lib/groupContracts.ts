import { call, getCurrentProperty } from "./api"

/** Group rate tables (kamra.group_contracts): the prices agreed with a tour
 *  operator per period, weekday and room use. */

export interface ContractRate {
  start_date: string
  end_date: string
  /** "mon,tue"; "" = every night */
  days_of_week: string
  double: number
  single: number
  triple: number
  double_for_one: number
}
export interface ContractMeal {
  label: string
  meal_plan: string
  price_per_adult: number
  price_per_child: number
}
export interface GroupContract {
  name: string
  contract_name: string
  company: string | null
  disabled: number
  included_meal_plan: string | null
  free_place_every: number
  terms: string
  rates: ContractRate[]
  meals: ContractMeal[]
}
export interface GroupContracts {
  contracts: GroupContract[]
  meal_plans: { name: string; label: string | null; code: string }[]
  companies: { name: string; company_name: string }[]
  can_edit: boolean
}

export const getGroupContracts = () =>
  call<GroupContracts>("kamra.group_contracts.group_contracts", { property: getCurrentProperty() })

/** The company's own table: the one with a period for every night, else its
 *  newest, so the screen names the missing night instead of the private price. */
export function tableFor(tables: GroupContract[], company: string, from: string, to: string) {
  const own = company ? tables.filter((c) => c.company === company) : []
  const nights: string[] = []
  for (const d = new Date(`${from}T00:00:00Z`); nights.length < 60 && d.toISOString().slice(0, 10) < to; d.setUTCDate(d.getUTCDate() + 1))
    nights.push(d.toISOString().slice(0, 10))
  const day = (d: string) => ["sun", "mon", "tue", "wed", "thu", "fri", "sat"][new Date(`${d}T00:00:00Z`).getUTCDay()]
  return own.find((c) => nights.every((d) => c.rates.some((r) =>
    r.start_date <= d && d <= r.end_date && (!r.days_of_week || r.days_of_week.includes(day(d)))))) ?? own[0]
}
