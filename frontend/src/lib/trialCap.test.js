// The join page's half of the weekly trial cap.
//
// backend/trial_cap.py enforces it; this turns the served state into words. The failures
// worth pinning are all about what the page PROMISES: a trial advertised over a week whose
// allowance has gone is the bait and switch this whole flow has been burned by twice, and
// a waiting list shown to somebody who was never eligible for a trial is a queue for
// nothing.
import { trialAvailable, scarcityNote, capNotice } from "./trialCap.js";

const cap = (o = {}) => ({
  enabled: true, cap: 10, taken: 4, left: 6, full: false,
  resets_at: "2026-12-07T00:00:00+00:00", ...o,
});

describe("trialAvailable", () => {
  it("is true while slots remain", () => {
    expect(trialAvailable(cap())).toBe(true);
    expect(trialAvailable(cap({ left: 1, taken: 9 }))).toBe(true);
  });

  it("is false only when the cap is on and spent", () => {
    expect(trialAvailable(cap({ left: 0, full: true }))).toBe(false);
  });

  it("treats an absent or disabled cap as no cap at all", () => {
    // An older backend, or a config fetch that failed. The page has to keep working
    // exactly as it did before the cap existed rather than hiding the trial.
    expect(trialAvailable(null)).toBe(true);
    expect(trialAvailable(undefined)).toBe(true);
    expect(trialAvailable({})).toBe(true);
    expect(trialAvailable(cap({ enabled: false, full: true }))).toBe(true);
  });
});

describe("scarcityNote", () => {
  it("says nothing while the number is still large", () => {
    // "10 of 10 left" is an attendance figure, not scarcity, and printing it every Monday
    // trains people to ignore the line by Thursday.
    expect(scarcityNote(cap({ left: 10, taken: 0 }))).toBe("");
    expect(scarcityNote(cap({ left: 7, taken: 3 }))).toBe("");
  });

  it("counts down once the number is small", () => {
    expect(scarcityNote(cap({ left: 6, taken: 4 }))).toBe("6 of 10 free trials left this week");
    expect(scarcityNote(cap({ left: 3, taken: 7 }))).toBe("3 of 10 free trials left this week");
  });

  it("reads as singular at one", () => {
    expect(scarcityNote(cap({ left: 1, taken: 9 }))).toBe("1 free trial left this week");
  });

  it("says nothing at all when the week is spent", () => {
    // capNotice owns that state. Two blocks both explaining it would contradict each
    // other the first time one of them changed.
    expect(scarcityNote(cap({ left: 0, full: true }))).toBe("");
  });

  it("says nothing when there is no cap", () => {
    expect(scarcityNote(null)).toBe("");
    expect(scarcityNote(cap({ enabled: false }))).toBe("");
  });
});

describe("capNotice", () => {
  const full = cap({ left: 0, taken: 10, full: true });

  it("is null while slots remain", () => {
    expect(capNotice({ cap: cap(), trialEligible: true })).toBeNull();
  });

  it("explains the spent week and names the date it refills", () => {
    const n = capNotice({ cap: full, trialEligible: true });
    expect(n.headline).toBe("This week's 10 free trials have gone");
    expect(n.resets).toBe("Monday 7 December");
    expect(n.reason).toContain("Monday 7 December");
  });

  it("is null for somebody who could never have had a trial", () => {
    // A returning ex-subscriber gets no free week whether or not this week is full, so a
    // waiting list for next week's would be a queue for something not on offer to them.
    expect(capNotice({ cap: full, trialEligible: false })).toBeNull();
  });

  it("is null when there is no cap", () => {
    expect(capNotice({ cap: null, trialEligible: true })).toBeNull();
    expect(capNotice({ cap: cap({ enabled: false, full: true }), trialEligible: true }))
      .toBeNull();
  });

  it("survives a malformed reset date rather than printing Invalid Date", () => {
    // Those two words on a payment page would be worse than no date at all.
    const n = capNotice({ cap: { ...full, resets_at: "not-a-date" }, trialEligible: true });
    expect(n.resets).toBe("");
    expect(n.reason).not.toContain("Invalid");
    expect(n.reason).toContain("each Monday");
  });

  it("survives a missing reset date", () => {
    const n = capNotice({ cap: { ...full, resets_at: null }, trialEligible: true });
    expect(n.resets).toBe("");
    expect(n.headline).toBe("This week's 10 free trials have gone");
  });
});
