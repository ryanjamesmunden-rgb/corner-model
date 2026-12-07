// READING THE POSSESSION SPLIT OUT LOUD.
//
// The backend (possession_splits.py) answers "what share of the ball does this side have
// against the top third of its league, and against the bottom third". This turns that
// into the sentence the panel prints, and it is a separate file for one reason: the
// sentence is the part that can be wrong in a way nobody notices. A panel that says
// "holds the ball against good teams" about a side that does the opposite is worse than
// no panel, and a claim is testable here where a JSX tree is not.
//
// WHAT THIS IS ALLOWED TO CLAIM. Possession is not in the corner model — it does not
// touch lambda, a fair price or an EV — so nothing here may be phrased as a prediction.
// The wording stays descriptive ("kept 55% against the top third") and the panel carries
// a badge saying so. The one inference offered is the shape label, and even that is a
// reading aid off two round thresholds rather than a measured cut.

/** Bands as the backend names them, strongest opposition first. */
export const BANDS = [
  ["strong", "Top third"],
  ["middle", "Middle third"],
  ["weak", "Bottom third"],
];

/**
 * Is there enough here to draw the panel at all?
 *
 * Deliberately NOT "did the request succeed". A side whose opponents are all unrated, or
 * a league the provider gives no possession for, returns a well-formed object full of
 * nulls — and drawing three empty rows and a dash invites the reader to believe the
 * absence means something about the team. Nothing to say means say nothing.
 */
export function hasSplit(data) {
  if (!data) return false;
  return BANDS.some(([key]) => (data[key]?.covered || 0) > 0);
}

/** The headline number, or null. Percentage points, negative for almost every side. */
export function delta(data) {
  const d = data?.delta;
  return typeof d === "number" && Number.isFinite(d) ? d : null;
}

/**
 * The sentence under the rows.
 *
 * THE SIGN IS THE WHOLE POINT, so it is spelled out in words rather than left to a
 * minus sign the reader has to interpret. Everybody has less of the ball against better
 * teams, so "down 6 points" is the normal case and the panel should not dress it as a
 * finding; what earns a sentence is a drop far bigger or far smaller than that.
 */
export function readout(data, { teamName } = {}) {
  const who = teamName || "This side";
  const d = delta(data);
  if (d === null) {
    return `Not enough games with possession on file to compare ${who}'s share against strong and weak opposition.`;
  }
  const strong = data?.strong?.possession;
  const weak = data?.weak?.possession;
  const pts = Math.abs(d).toFixed(1);
  const head = `${who} kept ${strong?.toFixed(1)}% against the top third and ${weak?.toFixed(1)}% against the bottom third`;
  if (data?.shape === "cedes_the_ball") {
    return `${head} — ${pts} points less when the opposition is good. A side that gives the ball up against better teams: its corners come from counter-attacks, not from camping in the other half.`;
  }
  if (data?.shape === "holds_the_ball") {
    return d >= 0
      ? `${head} — it has MORE of the ball against the top third, which is unusual and worth a look at who those games were against.`
      : `${head} — only ${pts} points less when the opposition is good. This side keeps the ball whoever it plays, so a step up in class takes less away from it.`;
  }
  return `${head} — ${pts} points less when the opposition is good, which is the ordinary pattern.`;
}

/** Short chip under the header. Never the sole basis for anything. */
export function shapeChip(data) {
  switch (data?.shape) {
    case "cedes_the_ball":
      return { label: "counters", tone: "amber" };
    case "holds_the_ball":
      return { label: "holds the ball", tone: "emerald" };
    case "normal":
      return { label: "normal drop-off", tone: "muted" };
    default:
      return null;
  }
}

/**
 * How many of this split's games had an opponent nobody could rate.
 *
 * Surfaced rather than hidden because it is the difference between "this team is hard to
 * read" and "the index is thin". A panel showing four games in a bucket when sixteen were
 * played has to say where the other twelve went.
 */
export function unratedNote(data) {
  const n = data?.unrated || 0;
  if (!n) return null;
  const total = data?.games || 0;
  return `${n} of ${total} games were against a side with too few games on file to rank — those are left out of both buckets.`;
}
