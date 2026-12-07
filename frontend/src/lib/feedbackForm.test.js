import {
  DEFAULT_TOPIC, MAX_LENGTH, MIN_LENGTH, TOPICS, canSend, errorText, hint, remaining,
} from "./feedbackForm";
import { note, safeUrl, showDonate, url } from "./donate";

describe("the feedback box's floors", () => {
  it("agrees with the server, which is the one that matters", () => {
    // feedback.py holds the same numbers. A client floor stricter than the server's
    // silently refuses messages it would have taken; looser, and the reader gets an
    // error after composing.
    expect(MIN_LENGTH).toBe(4);
    expect(MAX_LENGTH).toBe(2000);
    expect(TOPICS.map((t) => t.id)).toEqual(["idea", "bug", "data", "other"]);
    expect(TOPICS.some((t) => t.id === DEFAULT_TOPIC)).toBe(true);
  });

  it("will not send a slip of the keyboard", () => {
    expect(canSend("a")).toBe(false);
    expect(canSend("")).toBe(false);
    expect(canSend(null)).toBe(false);
  });

  it("will not send whitespace dressed as a message", () => {
    expect(canSend("    ")).toBe(false);
    expect(canSend("\n\n\n")).toBe(false);
  });

  it("sends a real one", () => {
    expect(canSend("The streak board would be better sorted by price")).toBe(true);
  });

  it("refuses one over the cap", () => {
    expect(canSend("x".repeat(MAX_LENGTH))).toBe(true);
    expect(canSend("x".repeat(MAX_LENGTH + 1))).toBe(false);
  });
});

describe("the hint under the box", () => {
  it("says nothing to somebody who has not started", () => {
    // an empty box telling you it is too short is scolding a reader for not typing yet
    expect(hint("")).toBe("");
    expect(hint("   ")).toBe("");
    expect(hint(null)).toBe("");
  });

  it("asks for more when there is barely anything", () => {
    expect(hint("ab")).toMatch(/little more/i);
  });

  it("stays quiet through the middle of a normal message", () => {
    expect(hint("The 5+ line on the streak board looks stale")).toBe("");
  });

  it("counts down only once it is close", () => {
    expect(hint("x".repeat(MAX_LENGTH - 150))).toMatch(/150 characters left/);
  });

  it("says how far over it is", () => {
    expect(hint("x".repeat(MAX_LENGTH + 10))).toMatch(/10 characters too long/);
  });

  it("counts the raw text, not the trimmed one", () => {
    expect(remaining("abc")).toBe(MAX_LENGTH - 3);
  });
});

describe("errors", () => {
  it("prefers the server's own words", () => {
    const err = { response: { status: 429, data: { detail: "Thanks — give it a minute." } } };
    expect(errorText(err)).toBe("Thanks — give it a minute.");
  });

  it("explains a 401 as something free rather than a wall", () => {
    expect(errorText({ response: { status: 401 } })).toMatch(/free/i);
  });

  it("has something to say for a bare 429", () => {
    expect(errorText({ response: { status: 429 } })).toMatch(/minute/i);
  });

  it("falls back for a network failure with no response at all", () => {
    expect(errorText(new Error("network"))).toMatch(/did not send/i);
    expect(errorText(null)).toMatch(/did not send/i);
  });

  it("ignores a non-string detail rather than rendering an object", () => {
    expect(errorText({ response: { status: 500, data: { detail: { a: 1 } } } }))
      .toMatch(/did not send/i);
  });
});

describe("the tip jar", () => {
  const configured = { donate_url: "https://ko-fi.com/cornermodel" };

  it("does not exist until the owner sets a URL", () => {
    expect(showDonate({}, { member: false })).toBe(false);
    expect(showDonate({ donate_url: "" }, { member: false })).toBe(false);
    expect(showDonate(null, { member: false })).toBe(false);
  });

  it("is not shown to paying members by default", () => {
    // somebody already paying £20 a month shown a tip jar reads as double-dipping
    expect(showDonate(configured, { member: true })).toBe(false);
    expect(showDonate(configured, { member: false })).toBe(true);
  });

  it("is shown to everyone when the owner says so", () => {
    const both = { ...configured, donate_ask_members: true };
    expect(showDonate(both, { member: true })).toBe(true);
  });

  it("refuses a link that is not an external http(s) URL", () => {
    expect(safeUrl("javascript:alert(1)")).toBe("");
    expect(safeUrl("/donate")).toBe("");
    expect(safeUrl("data:text/html,hi")).toBe("");
    expect(safeUrl("not a url")).toBe("");
    expect(safeUrl("")).toBe("");
    expect(safeUrl(null)).toBe("");
  });

  it("accepts the hosts people actually use", () => {
    for (const u of ["https://ko-fi.com/x", "https://buy.stripe.com/abc",
                     "https://paypal.me/x", "http://tips.example.com"]) {
      expect(safeUrl(u)).toBeTruthy();
    }
  });

  it("will not render a box whose link was refused", () => {
    expect(showDonate({ donate_url: "javascript:alert(1)" }, { member: false })).toBe(false);
    expect(url({ donate_url: "javascript:alert(1)" })).toBe("");
  });

  it("uses the owner's own line, or says something rather than nothing", () => {
    expect(note({ donate_note: "Keeps the servers on." })).toBe("Keeps the servers on.");
    // a bare "Donate" button asks for money without saying what for
    expect(note({})).toMatch(/free boards/i);
    expect(note({ donate_note: "   " })).toMatch(/free boards/i);
  });
});
