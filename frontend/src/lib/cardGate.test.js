/**
 * The cards gate, tested on both ways of getting it wrong.
 *
 * Too open and nothing changes: the column stays eight rows deep and the measured rows
 * about goals and corners still fall off the bottom of a phone. Too tight and the gate
 * eats the fixture it exists for — a game with a red in the last meeting, or a side that
 * fouls half again as much as its league, is precisely when a sending-off is the biggest
 * swing in the market.
 *
 * The other failure is quieter: a sixth card row added to the server later and not added
 * to a hardcoded list here, which would put it back on every fixture with nothing to say
 * about it. That is why the server tags a family and this gates on the tag.
 */
import {
  CARD_FAMILY, H2H_CARD_BAR, RED_RUN_BAR, cardGameSignal, hiddenCardCount, isCardFactor,
  visibleFactors,
} from "./cardGate";

const card = (key, over = {}) =>
  ({ key, family: CARD_FAMILY, kind: "watch", title: key, ...over });

/** A quiet, ordinary fixture: nothing about it says cards. */
const QUIET = [
  { key: "chase", kind: "risk", title: "They fade when behind" },
  { key: "early_goal", kind: "risk", title: "An early goal for them" },
  card("card_climate", { cards_per_match: 3.2 }),
  card("discipline_team", { hot: false }),
  card("discipline_opp", { hot: false }),
  card("h2h_cards", { cards: 2, reds: 0, meetings: 3 }),
  card("red_card", { reds: 0, kind: "boost" }),
];

describe("what counts as a card row", () => {
  test("the family tag is what decides it", () => {
    expect(isCardFactor(card("anything_new"))).toBe(true);
    expect(isCardFactor({ key: "chase", kind: "risk" })).toBe(false);
  });

  test("A ROW THE SERVER ADDS LATER IS GATED WITHOUT A CHANGE HERE", () => {
    // The failure this tags against: a sixth card row shipped server-side, missing from
    // a hardcoded list in the client, and back on every fixture saying nothing.
    const withNew = [...QUIET, card("second_yellows", { })];
    expect(visibleFactors(withNew).some((f) => f.key === "second_yellows")).toBe(false);
  });

  test("a server mid-deploy, sending no family, still gates on the known keys", () => {
    const old = [{ key: "card_climate", kind: "watch", cards_per_match: 3.0 },
                 { key: "chase", kind: "risk" }];
    expect(visibleFactors(old).map((f) => f.key)).toEqual(["chase"]);
  });
});

describe("an ordinary fixture", () => {
  test("the cards family is held back", () => {
    expect(cardGameSignal(QUIET)).toBe(false);
    expect(visibleFactors(QUIET).map((f) => f.key)).toEqual(["chase", "early_goal"]);
  });

  test("and the goals and corners rows are untouched", () => {
    // The whole point. These are what the gate exists to make room for.
    expect(visibleFactors(QUIET)).toHaveLength(2);
    expect(hiddenCardCount(QUIET)).toBe(5);
  });
});

describe("a fixture that really is a card game", () => {
  test("a side fouling well above its league opens the gate", () => {
    expect(cardGameSignal([...QUIET.slice(0, 3), card("discipline_team", { hot: true })]))
      .toBe(true);
  });

  test("an older server says hot by using a kind other than watch", () => {
    const row = { key: "discipline_opp", family: CARD_FAMILY, kind: "boost" };
    expect(cardGameSignal([row])).toBe(true);
    // ...but an explicit hot:false is believed over the kind, not ignored.
    expect(cardGameSignal([{ ...row, hot: false }])).toBe(false);
  });

  test("a cardy last meeting opens it", () => {
    expect(cardGameSignal([card("h2h_cards", { cards: H2H_CARD_BAR, reds: 0 })])).toBe(true);
    expect(cardGameSignal([card("h2h_cards", { cards: H2H_CARD_BAR - 1, reds: 0 })])).toBe(false);
  });

  test("A SINGLE RED IN THE LAST MEETING IS ENOUGH ON ITS OWN", () => {
    // One red is the biggest swing there is in this market and need not be accompanied
    // by a pile of yellows. Requiring two signals would silence exactly this fixture.
    expect(cardGameSignal([card("h2h_cards", { cards: 1, reds: 1 })])).toBe(true);
  });

  test("a side sent off repeatedly opens it — ONE RED DOES NOT", () => {
    // Seen on Oviedo v Celta de Vigo II: one red in fifteen games opened the whole family,
    // on the strength of a number whose own row reads "too few either way to turn into a
    // rate". The server marks any red at all as `risk`, so the count has to be read.
    expect(cardGameSignal([card("red_card", { reds: RED_RUN_BAR, kind: "risk" })])).toBe(true);
    expect(cardGameSignal([card("red_card", { reds: 1, kind: "risk" })])).toBe(false);
    expect(cardGameSignal([card("red_card", { reds: 0, kind: "boost" })])).toBe(false);
  });

  test("THE LEAGUE NEVER OPENS IT, however many cards it averages", () => {
    // A league rate is the same for every fixture in the league, so gating on it switches
    // the four rows back on permanently across a whole competition and distinguishes
    // nothing. The Premier League's real figures — 4.4 a match, a red in 24% — are the
    // case that proves it: cardy by any reasonable bar, and still not a fact about THIS
    // game. It is context once the gate is open.
    expect(cardGameSignal([card("card_climate", { cards_per_match: 6.0 })])).toBe(false);
    expect(cardGameSignal([card("card_climate", { cards_per_match: 4.4 })])).toBe(false);
  });

  test("once open, every card row comes back, in the server's order", () => {
    const hot = [...QUIET];
    hot[3] = card("discipline_team", { hot: true });
    expect(visibleFactors(hot)).toEqual(hot);
    expect(hiddenCardCount(hot)).toBe(0);
  });
});

describe("nothing to gate", () => {
  test("empty and missing input are handled rather than thrown on", () => {
    expect(visibleFactors([])).toEqual([]);
    expect(visibleFactors(undefined)).toEqual([]);
    expect(cardGameSignal(undefined)).toBe(false);
    expect(hiddenCardCount(undefined)).toBe(0);
  });

  test("a factor list with no card rows at all is passed straight through", () => {
    const rows = [{ key: "chase", kind: "risk" }];
    expect(visibleFactors(rows)).toEqual(rows);
  });
});
