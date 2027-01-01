// The channel's monthly record — the numbers, in one place.
//
// WHY THIS IS ITS OWN FILE. The join page owned this list and the review card now needs the
// same months. Two copies of a results table is the one duplication that cannot be allowed
// here: they would disagree the first month somebody updated one of them, and the thing
// they would disagree about is what the account publicly claims it has made. The page and
// the card read this, or they read nothing.
//
// STATED FIGURES, NOT COMPUTED, AND THE LABEL SAYS SO. The site cannot verify these: its
// ledger holds the model's automated selections, not the picks actually sent out, so there
// is nothing here to check them against. Anything drawing these has to carry that line —
// a number a buyer cannot check is worth exactly what its source is worth, and dressing it
// as site-verified is the fastest way to lose someone.
//
// WHAT IS VERIFIABLE SITS BESIDE THEM, never merged into them: /api/results grades every
// streak the site published, before kick-off, off a frozen snapshot. That record is a hit
// rate with its denominator, not units, because those rows carry a line and no price. The
// two must stay visibly separate wherever they are shown together.
//
// EDIT THIS LIST EACH MONTH. It becomes computed — and checkable — once the picks actually
// sent out are logged through POST /api/picks with their prices.
//
// A MONTH STILL RUNNING CARRIES `partial: true`, which labels the row AND the total.
// September at +16 beside two closed months, with the total reading as final, is a true
// number arranged into a false impression. Drop the flag when the month closes.

/** Newest last, as the join page lists them. */
export const CHANNEL_RESULTS = [
  { period: "June - July", units: 17.14 },
  { period: "August", units: 20.73 },
  // CLOSED AT A LOSS, and it stays on the list. A results table that drops its losing
  // months is not a record, it is a selection — and the one month that proves the other
  // two are being reported honestly is the one that went the wrong way. The `partial` flag
  // is gone because the month is over; it read +16.00 month-to-date on 30 September and
  // finished here.
  { period: "September", units: -12.54 },
  // Closed. Stored to three decimals because that is the figure as recorded; the table
  // renders two, so it reads +48.70. The stored number stays exact rather than being
  // pre-rounded, so the total is summed from the record and not from its display.
  { period: "October", units: 48.698 },
  // CLOSED AT A LOSS, and it stays on the list for the same reason September does. It is
  // also the month that follows the best one on the table, which is the sequence a buyer
  // most needs to see: +48.70 then -18.92 is what this actually looks like, and a table
  // running June to October with November quietly missing would be a selection wearing a
  // record's clothes.
  { period: "November", units: -18.92 },
];

/**
 * One month of VIP at STAKED units. Deliberately not a row in CHANNEL_RESULTS: that table
 * is flat 1 point a pick, and adding staked units to it would make the total meaningless.
 *
 * 1-21 December is the total posted in the channel; 22-31 is settled bet by bet at posted
 * prices. Four bets with no confirmed result (4u) are counted as losses, so this can only
 * understate. If their results turn up, correct the figure here.
 */
export const VIP_MONTH = {
  period: "December 2026",
  units: 30.51,
  staked: 261.5,
  winningDays: 18,
  losingDays: 10,
};

/** Where these came from, in one line, for anything that publishes them. */
export const SOURCE_NOTE = "Units as recorded in the channel. Every pick posted before "
  + "kick-off, at the price taken.";

/**
 * The most recent `n` periods, newest first — the shape a review card wants.
 *
 * NEWEST FIRST because a review leads on the month just gone; the join page's table reads
 * oldest first because it is showing a history. Same data, and neither reverses the other
 * in place.
 */
export const recentPeriods = (n = 3, rows = CHANNEL_RESULTS) =>
  [...(rows || [])].slice(-Math.max(1, n)).reverse();
