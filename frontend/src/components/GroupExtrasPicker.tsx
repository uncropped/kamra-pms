import { cur, fmtAmount } from "../lib/money"
import { t as translate } from "../lib/i18n"
import type { ChosenExtras, ContractExtra } from "../lib/groupContracts"

/** The extras of a group rate table: tick the ones the group takes, and type
 *  how many when it isn't everyone. */
export default function GroupExtrasPicker({ offered, chosen, billed, disabled, onChange }: {
  offered: ContractExtra[]
  chosen: ChosenExtras
  /** experiences already on the group bill: they stay */
  billed?: string[]
  disabled?: boolean
  onChange: (c: ChosenExtras) => void
}) {
  return (
    <div className="space-y-1.5">
      {offered.map((x) => {
        const on = x.experience in chosen
        const label = x.label ?? x.experience
        return (
          <div key={x.experience} className="flex min-h-8 flex-wrap items-center gap-2 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={on} disabled={disabled || billed?.includes(x.experience)}
                onChange={() => {
                  const next = { ...chosen }
                  if (on) delete next[x.experience]
                  else next[x.experience] = ""
                  onChange(next)
                }} />
              {label}
              <span className="text-xs text-zinc-500">{cur()}{fmtAmount(x.price)} · {translate(x.charge_by)}</span>
            </label>
            {on && (
              <input type="number" min={0} step={1} disabled={disabled}
                className="w-28 rounded-lg border border-zinc-300 bg-white px-2 py-1 text-sm"
                aria-label={translate("How many: {v0}", { v0: label })}
                placeholder={x.charge_by.startsWith("Group") ? "1" : translate("Everyone")}
                value={chosen[x.experience]} onChange={(e) => onChange({ ...chosen, [x.experience]: e.target.value })} />
            )}
          </div>
        )
      })}
    </div>
  )
}
