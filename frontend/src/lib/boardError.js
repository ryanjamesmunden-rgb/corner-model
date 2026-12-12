// WHAT A FAILED BOARD REQUEST SHOULD SAY, as a pure function so it can be tested.
//
// THE BUG THIS EXISTS TO STOP. StreakFinder caught every error with
// `.catch(() => setRows([]))`, so a 502, a timeout and a board with genuinely nothing on
// it all rendered the same sentence: "No teams match this streak. Try a lower line or a
// wider window." The page told the reader their filters were wrong when the request had
// failed — and it did so on precisely the filters that fail, because /api/streaks serves
// exactly one prebuilt board (5/5, over, team corners, all leagues) and every other
// combination runs a live scan. Reported as "the 5/5 streaks come up and nothing else
// does", which is an accurate description of a cache boundary and reads as a broken
// filter.
//
// So the component asks this module what happened, and the answer distinguishes three
// things a reader needs told apart: the server refused, the server never answered, and
// the server answered with an empty list.

/** Did this request never get an answer, as opposed to getting a bad one? */
export const isTimeout = (err) =>
  err?.code === "ECONNABORTED" || err?.code === "ETIMEDOUT"
  || /timeout/i.test(err?.message || "");

/**
 * One line explaining a failed board request, for a reader rather than a developer.
 *
 * NEVER THE RAW ERROR. An axios message ("Request failed with status code 502",
 * "timeout of 45000ms exceeded") names the transport and not the problem, and a reader
 * who sees one has to guess whether their filter, their connection or the site is at
 * fault — which is the guessing this whole module exists to end.
 */
export const boardErrorText = (err) => {
  if (!err) return null;
  const status = err?.response?.status;
  const detail = err?.response?.data?.detail;
  // The server's own sentence wins when it sent one: 503 from a screen on its rebuild
  // cooldown says how long to wait, which is more use than anything inferable here.
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (isTimeout(err)) return "The request timed out before the server answered.";
  if (status === 401) return "Sign in to see this board.";
  if (status === 402) return "This board is for members.";
  if (status === 503) return "The server is busy rebuilding this board.";
  if (status >= 500) return `The server answered ${status}.`;
  if (status) return `The request was rejected (${status}).`;
  // No response at all: the request never reached a server, or the reply had no CORS
  // header on it — which is what a dead worker behind Render's proxy looks like from a
  // browser, and is reported as a CORS error rather than as the outage it is.
  return "Could not reach the server.";
};

/**
 * Which of the three empty states a board is in.
 *
 * `failed` beats everything: a board that could not be fetched has no business claiming
 * anything about what matches. Then a client-side filter that cut every row, which must
 * not be blamed on the server-side one. Then genuinely nothing.
 */
export const emptyReason = ({ failed, fetched, shown }) => {
  if (failed) return "failed";
  if ((fetched || 0) > 0 && (shown || 0) === 0) return "filtered";
  if ((shown || 0) === 0) return "none";
  return null;
};
