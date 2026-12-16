import { useState } from "react";

/**
 * The model's chart and the record's chart, as one chart with a toggle.
 *
 * WHAT WAS WRONG. "How likely is it?" and "How often has it happened?" were two separate
 * sections, 425px and 572px, a thousand pixels apart, and they are the SAME CONTROL: a
 * bar chart with a tappable line. One plots what the model thinks, the other what the
 * teams have actually done. Nothing labelled which was which once you had scrolled
 * between them, and the pair is the single most confusable thing on the page — they
 * answer two halves of one question and look identical.
 *
 * Together they are one question with two answers, which is a toggle. It saves ~500px
 * and, more usefully, puts the forecast and the record one tap apart so they can
 * actually be compared instead of remembered.
 *
 * NEITHER CHART IS REWRITTEN. They are complicated, correct, and separately tested; a
 * merged implementation would be a third chart that could disagree with both. This is a
 * frame around the two that exist.
 */
export default function ChartPair({ model, record, modelLabel = "Model",
                                    recordLabel = "Record" }) {
  const [show, setShow] = useState("model");

  // Either half can be absent — the model chart is members-only and the record needs
  // games on file — and with one side missing a toggle is a control that does nothing.
  if (!model && !record) return null;
  if (!model || !record) return <>{model || record}</>;

  const tabs = [["model", modelLabel, "What the model expects"],
                ["record", recordLabel, "What these two have actually done"]];

  return (
    <div data-testid="chart-pair">
      <div className="flex items-center gap-1 mb-2" role="tablist"
        aria-label="Forecast or record">
        {tabs.map(([v, label, hint]) => (
          <button key={v} onClick={() => setShow(v)} role="tab" aria-selected={show === v}
            title={hint} data-testid={`chart-pair-${v}`}
            className={`text-[11px] px-2.5 py-1 rounded transition-colors ${
              show === v ? "bg-primary text-primary-foreground font-medium"
                         : "text-muted-foreground hover:text-foreground"}`}>
            {label}
          </button>
        ))}
      </div>
      {/* BOTH STAY MOUNTED, hidden rather than unmounted. Each holds a line the reader
          has tapped, and throwing that away on every toggle would make comparing the
          two — the entire reason they are now side by side — impossible. */}
      <div className={show === "model" ? "" : "hidden"}>{model}</div>
      <div className={show === "record" ? "" : "hidden"}>{record}</div>
    </div>
  );
}
