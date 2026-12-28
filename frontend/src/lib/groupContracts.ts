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
export const CHARGE_BY = [
  "Guest and night", "Guest and stay", "Room and night", "Group and night", "Group and stay",
] as const
export interface ContractExtra {
  experience: string
  label?: string
  charge_by: string
  price: number
}
/** rooms kept for the operator every night, given back by themselves */
export interface Allotment {
  start_date: string
  end_date: string
  days_of_week: string
  rooms: number
  release_days: number
  /** fewer unused rooms than this go on sale at once */
  min_rooms: number
  /** the first night still held, null once all are released */
  held_from?: string | null
}
/** an extra a group takes, priced and counted by the server */
export interface GroupExtra extends ContractExtra {
  /** typed by the desk; 0 = everyone */
  quantity: number
  charged_qty: number
  posted_qty: number
  total: number
}
/** the extras a group has chosen: experience -> how many ("" = everyone) */
export type ChosenExtras = Record<string, string>
export const chosenPayload = (chosen: ChosenExtras, offered: ContractExtra[]) =>
  offered.filter((x) => x.experience in chosen)
    .map((x) => ({ experience: x.experience, quantity: Number(chosen[x.experience]) || 0 }))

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
  extras: ContractExtra[]
  allotments: Allotment[]
}
export interface GroupContracts {
  contracts: GroupContract[]
  meal_plans: { name: string; label: string | null; code: string }[]
  extras: { name: string; experience_name: string; price: number }[]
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
