// THE PANEL WHERE A READER MAKES THE NUMBERS THEIR OWN.
//
// Three settings, and each one exists because a number on this site is harder to read
// without it: prices in the notation they think in, the record in their own money, and an
// accent that is not the one colour everybody else gets. prefs.js has the reasoning.
//
// EVERY CONTROL SHOWS ITS EFFECT RATHER THAN NAMING A CONVENTION. "Fractional" means
// nothing next to "Decimal" to somebody who is not sure which they want; "10/11" next to
// "1.91" means everything, and it is the same price both times.
import { Check, RotateCcw } from "lucide-react";
import { usePrefs } from "@/context/PrefsContext";
import { ACCENTS, DEFAULTS, isDefault } from "@/lib/prefs";
import { FORMATS, FORMAT_EXAMPLES, FORMAT_LABELS } from "@/lib/oddsFormat";
import { CURRENCIES, moneyOn, symbolFor, unitsWithMoney } from "@/lib/money";

function Row({ title, hint, children }) {
  return (
    <div className="py-3 border-t border-border first:border-t-0">
      <div className="flex items-baseline justify-between gap-3 mb-2">
        <span className="text-xs font-semibold">{title}</span>
      </div>
      {children}
      {hint && <p className="text-[11px] text-muted-foreground mt-1.5">{hint}</p>}
    </div>
  );
}

export default function Preferences() {
  const { prefs, setPref, reset } = usePrefs();
  const on = moneyOn(prefs);

  return (
    <div className="bg-card border border-border rounded-lg p-4" data-testid="preferences">
      <div className="flex items-baseline justify-between gap-3 mb-1">
        <h3 className="font-head font-semibold text-sm">Display</h3>
        {!isDefault(prefs) && (
          <button onClick={reset} data-testid="prefs-reset"
            className="flex items-center gap-1 text-[11px] text-muted-foreground
              hover:text-foreground transition-colors">
            <RotateCcw className="h-3 w-3" /> Reset
          </button>
        )}
      </div>
      {/* THE LIMIT, STATED. These live in this browser and do not follow somebody to a
          second device. That is a real constraint of keeping them local, and a reader
          who sets a stake on their laptop and opens their phone should have been told. */}
      <p className="text-[11px] text-muted-foreground mb-2">
        Saved on this device. They apply straight away and are not tied to your account,
        so a different phone or browser starts fresh.
      </p>

      <Row title="Odds"
        hint="Everything is priced in decimal underneath — this only changes how it reads.">
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Odds format">
          {FORMATS.map((f) => (
            <button key={f} onClick={() => setPref("oddsFormat", f)}
              data-testid={`prefs-odds-${f}`}
              aria-pressed={prefs.oddsFormat === f}
              className={`flex items-baseline gap-2 rounded-md border px-2.5 py-1.5 text-xs
                transition-colors ${prefs.oddsFormat === f
                  ? "border-primary bg-primary/10 text-foreground"
                  : "border-border text-muted-foreground hover:text-foreground hover:bg-white/5"}`}>
              <span>{FORMAT_LABELS[f]}</span>
              {/* The same price in each, so the choice shows its effect. */}
              <span className="font-mono-data text-[11px] text-muted-foreground">
                {FORMAT_EXAMPLES[f]}
              </span>
            </button>
          ))}
        </div>
      </Row>

      <Row title="Units in money"
        hint={on
          ? "Units stay the record — the money is the translation, at your stake."
          : "The record is kept in units at a flat 1u stake. Set a stake and every figure also shows what it was worth to you."}>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={prefs.currency}
            onChange={(e) => setPref("currency", e.target.value)}
            data-testid="prefs-currency"
            aria-label="Currency"
            className="bg-background border border-border rounded-md px-2 py-1.5 text-xs">
            <option value="">Units only</option>
            {CURRENCIES.map((c) => (
              <option key={c.code} value={c.code}>{c.symbol} {c.label}</option>
            ))}
          </select>
          <label className="flex items-center gap-1.5">
            <span className="text-[11px] text-muted-foreground">1u =</span>
            <span className="relative">
              <span className="absolute left-2 top-1/2 -translate-y-1/2 text-xs
                text-muted-foreground pointer-events-none">
                {symbolFor(prefs.currency)}
              </span>
              <input
                type="text" inputMode="decimal"
                value={prefs.unitStake}
                onChange={(e) => setPref("unitStake", e.target.value)}
                placeholder="25"
                disabled={!prefs.currency}
                data-testid="prefs-stake"
                aria-label="What one unit is worth"
                className={`w-24 bg-background border border-border rounded-md py-1.5 text-xs
                  font-mono-data ${symbolFor(prefs.currency) ? "pl-6 pr-2" : "px-2"}
                  disabled:opacity-40`} />
            </span>
          </label>
        </div>
        {/* A WORKED EXAMPLE, not a promise. Uses a real figure so the reader can see the
            shape of what every board will now print. */}
        {on && (
          <p className="text-[11px] text-muted-foreground mt-2" data-testid="prefs-money-example">
            A +12.4u month reads as{" "}
            <span className="font-mono-data text-foreground">
              {unitsWithMoney(12.4, prefs)}
            </span>
          </p>
        )}
      </Row>

      <Row title="Accent" hint="Cosmetic only — nothing about the numbers changes.">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Accent colour">
          {ACCENTS.map((a) => (
            <button key={a.id} onClick={() => setPref("accent", a.id)}
              data-testid={`prefs-accent-${a.id}`}
              aria-pressed={prefs.accent === a.id}
              title={a.label}
              className={`h-7 w-7 rounded-full border-2 grid place-items-center transition-transform
                ${prefs.accent === a.id ? "border-foreground scale-110" : "border-transparent"}`}
              style={{ backgroundColor: `hsl(${a.hsl})` }}>
              {prefs.accent === a.id && <Check className="h-3.5 w-3.5 text-black" />}
              <span className="sr-only">{a.label}</span>
            </button>
          ))}
        </div>
      </Row>

      {/* WHAT IS NOT HERE, SAID RATHER THAN LEFT TO BE DISCOVERED. A light theme is a
          different job — every surface on this site is built dark — and promising one in
          a settings panel that does not have it is worse than not mentioning it. */}
      <p className="text-[10px] text-muted-foreground/70 pt-3 border-t border-border">
        The site is dark throughout. A light theme is a bigger change than an accent and
        is not here yet.
      </p>
    </div>
  );
}

export { DEFAULTS };
