import {
  HISTORY_TURNS,
  allowanceNote,
  askErrorText,
  historyFor,
  namesABet,
} from "./ask";

const err = (status, detail) => ({ response: { status, data: detail ? { detail } : {} } });

describe("askErrorText", () => {
  it("does not tell a paying member to subscribe when they hit the allowance", () => {
    // THE BUG THIS EXISTS FOR. This endpoint answers 402 for BOTH "not a member" and
    // "allowance spent". The generic members-only wording would tell someone who is
    // already paying to subscribe, which is the worst thing it could say to them.
    expect(askErrorText(err(402, "You have used this month's assistant allowance (31 questions). It resets on the 1st.")))
      .toContain("allowance");
    expect(askErrorText(err(402, "You have used this month's assistant allowance.")))
      .not.toMatch(/subscribe|sign up/i);
  });

  it("falls back on 402 to wording that works for a member and a non-member alike", () => {
    expect(askErrorText(err(402))).toBe("Asking is part of the membership.");
  });

  it("asks a signed-out reader to sign in", () => {
    expect(askErrorText(err(401))).toBe("Sign in to ask a question.");
  });

  it("passes the server's wording through on a question too broad to settle", () => {
    expect(askErrorText(err(400, "That question needed more digging than one answer allows.")))
      .toContain("more digging");
  });

  it("says the assistant is off rather than broken when it is unconfigured", () => {
    expect(askErrorText(err(503))).toMatch(/not switched on/i);
  });

  it("handles a network error with no response at all", () => {
    expect(askErrorText({ message: "Network Error" })).toBe("Network Error");
    expect(askErrorText(undefined)).toBe("Could not answer that right now.");
  });
});

const turn = (role, text, over = {}) => ({ role, text, ...over });

describe("historyFor", () => {
  it("sends text only, in order", () => {
    expect(historyFor([turn("user", "a"), turn("assistant", "b")]))
      .toEqual([{ role: "user", content: "a" }, { role: "assistant", content: "b" }]);
  });

  it("keeps only the tail, because every turn sent is billed again every turn", () => {
    const many = Array.from({ length: 20 }, (_, i) => turn("user", `q${i}`));
    const out = historyFor(many);
    expect(out).toHaveLength(HISTORY_TURNS);
    expect(out[out.length - 1].content).toBe("q19");
  });

  it("drops a failed turn, so an error bubble is never read back as context", () => {
    const out = historyFor([turn("user", "a"), turn("assistant", "oops", { error: true })]);
    expect(out).toEqual([{ role: "user", content: "a" }]);
  });

  it("drops a turn still in flight", () => {
    const out = historyFor([turn("user", "a"), turn("assistant", "", { pending: true })]);
    expect(out).toEqual([{ role: "user", content: "a" }]);
  });

  it("drops blank and non-text turns rather than sending empty content", () => {
    expect(historyFor([turn("user", "   "), turn("user", null), turn("system", "x")]))
      .toEqual([]);
  });

  it("is an empty list for an empty thread", () => {
    expect(historyFor([])).toEqual([]);
    expect(historyFor(null)).toEqual([]);
  });
});

describe("allowanceNote", () => {
  it("says nothing while there is plenty left", () => {
    // A counter on screen from the first question turns a generous allowance into
    // something to ration.
    expect(allowanceNote({ allowance_left_pct: 90 })).toBeNull();
    expect(allowanceNote({ allowance_left_pct: 26 })).toBeNull();
  });

  it("warns once it is running down", () => {
    expect(allowanceNote({ allowance_left_pct: 20 })).toContain("20%");
    expect(allowanceNote({ allowance_left_pct: 20 })).toContain("resets on the 1st");
  });

  it("says nothing when it is already spent — the error says that instead", () => {
    expect(allowanceNote({ allowance_left_pct: 0, exhausted: true })).toBeNull();
  });

  it("says nothing when there is no allowance to report", () => {
    expect(allowanceNote(null)).toBeNull();
    expect(allowanceNote({})).toBeNull();
  });
});

describe("namesABet", () => {
  it("spots an answer that names a price", () => {
    expect(namesABet("6+ Brann corners at 2.10 with Bet365")).toBe(true);
    expect(namesABet("Back the 5+ line [1.91]")).toBe(true);
  });

  it("leaves a plain record alone", () => {
    // A record is not a bet, and stamping 18+ on "they have done it 7 of 10 times" makes
    // the warning furniture that nobody reads where it matters.
    expect(namesABet("Barnsley have reached 6+ corners in 5 of their last 10 at home."))
      .toBe(false);
    expect(namesABet("7 of 10 at home, 70% — the league averages 5.4 a side.")).toBe(false);
  });

  it("errs toward showing the warning, because the other error is the one that matters", () => {
    // A league average with two decimals trips it. Accepted: an extra 18+ line is
    // clutter, a named bet with no warning is not shippable.
    expect(namesABet("The league averages 5.39 corners a side.")).toBe(true);
  });

  it("handles nothing at all", () => {
    expect(namesABet("")).toBe(false);
    expect(namesABet(null)).toBe(false);
  });
});
