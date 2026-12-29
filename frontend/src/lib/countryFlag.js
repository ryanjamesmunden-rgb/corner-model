// Country flags for shared board text.
//
// The share buttons put a board on Telegram or X as plain text, where the league name is
// the first thing that gets cut for length and the last thing a skimming reader takes in.
// A flag survives both: it sits at the head of the line, costs one character, and says
// which country's football the row is about before the team name is even read.
//
// The flag is derived from the LEAGUE ID, not the league name. Ids carry a stable
// three-letter country prefix (`nor-el`, `nor-d1`), while names collide across borders —
// "Bundesliga" is Germany and Austria, "Super League" is Switzerland and Greece — so a
// name lookup would silently mis-flag rows. Keep this in step with LEAGUE_META in
// backend/leagues_meta.py; test_share_flags.py fails if a league is added without one.
//
// A note on rendering: regional-indicator flags show as letter pairs on Windows, which
// has no flag glyphs. That is the platform, not this map — the text still reads fine,
// and everywhere the audience actually is (phones, Telegram, X on mobile) draws them.

// League-id prefix -> ISO 3166-1 alpha-2, or a subdivision code for the home nations,
// which have their own flags rather than a country code.
const CODES = {
  eng: "gb-eng",
  sco: "gb-sct",
  wal: "gb-wls",
  aus: "AU",
  nor: "NO",
  ned: "NL",
  bra: "BR",
  ita: "IT",
  fra: "FR",
  esp: "ES",
  ger: "DE",
  por: "PT",
  bel: "BE",
  tur: "TR",
  usa: "US",
  den: "DK",
  sui: "CH",
  aut: "AT",
  gre: "GR",
  jpn: "JP",
  arg: "AR",
  pol: "PL",
  // Seeded demo leagues — real for anyone running without a provider key.
  fin: "FI",
  swe: "SE",
};

// COMPETITIONS WITH NO COUNTRY, keyed by the WHOLE league id rather than a prefix.
//
// The lookups below slice the first three characters off a league id, which works because
// every league id carries a country prefix — `nor-el`, `eng-pl`. A cup id does not: "ucl"
// is three characters of competition, and slicing it produces "ucl", which is not in
// CODES, so the row shares with a bare bullet while every line around it carries a flag.
//
// Matched whole, and checked FIRST, so a cup id can never be read as a country prefix by
// accident — a future "usa-cup" must flag as the United States, not as a cup.
//
// THE THREE EUROPEAN TIES GET THE SAME BADGE, on purpose. A trophy says "this is a
// European tie, not a league game", which is the thing a reader needs to know at a
// glance; three different emoji would be three things to learn and would imply a ranking
// between the competitions that the marker is not making. The name is right next to it
// and says which one it is.
const COMPETITIONS = {
  ucl: "\u{1F3C6}",      // trophy: a European tie has no one country to fly
  uel: "\u{1F3C6}",
  uecl: "\u{1F3C6}",
  // A CUP CAN HAVE A COUNTRY, which the three above do not and this one does. The EFL
  // Trophy is League One and League Two sides playing in England, so the England flag is
  // both the honest badge and the useful one — a trophy here would announce "European
  // tie" about a Tuesday night in Accrington, which is the opposite of what the marker
  // is for. It lives in this map rather than CODES because the lookup slices three
  // characters off a league id and "efl" is not a country; matched whole, it cannot be.
  //
  // Written as escapes, not by calling subdivision(): that helper is a const declared
  // below this object, so calling it here would be a temporal-dead-zone ReferenceError
  // at module load. Same sequence it would build for "gb-eng".
  eflt: "\u{1F3F4}\u{E0067}\u{E0062}\u{E0065}\u{E006E}\u{E0067}\u{E007F}",
};

// The short text code for a cup that HAS a country, for the image path that cannot trust
// flag glyphs. A cup absent from here has no honest code — see countryCodeFor.
const COMPETITION_CODES = {
  eflt: "ENG",
};

// Two letters -> the pair of regional indicator symbols the platform draws as a flag.
const regional = (iso) =>
  [...iso.toUpperCase()].map((c) => String.fromCodePoint(0x1f1e6 + c.charCodeAt(0) - 65)).join("");

// England and Scotland are subdivisions, not countries: a black flag followed by the
// subdivision code in tag characters, terminated by the cancel tag.
const subdivision = (code) =>
  "\u{1F3F4}"
  + [...code.replace(/-/g, "").toLowerCase()].map((c) => String.fromCodePoint(0xe0000 + c.charCodeAt(0))).join("")
  + "\u{E007F}";

/**
 * A short country code for a league id — "NO", "ENG" — for places a flag emoji can't be
 * trusted. Text shares are read on the reader's own device, so a flag that doesn't render
 * is one reader's problem; a generated IMAGE bakes whatever the creator's machine drew
 * into a PNG that everyone then sees, and Windows has no flag glyphs at all. See
 * lib/storyImage, which probes for that and falls back to this.
 */
export const countryCodeFor = (leagueId) => {
  const id = String(leagueId || "").toLowerCase();
  // A EUROPEAN cup has no country, and there is no honest short code for "twenty of
  // them", so the caller falls back to plain text rather than a made-up one. A domestic
  // cup does have one, and withholding it would lose the England that a Windows reader
  // of a generated image gets instead of a flag they cannot see.
  if (COMPETITIONS[id]) return COMPETITION_CODES[id] || "";
  const code = CODES[id.slice(0, 3)];
  if (!code) return "";
  return code.includes("-") ? code.split("-")[1].toUpperCase() : code.toUpperCase();
};

/** The flag for a league id, or "" when the league isn't one we know. */
export const flagFor = (leagueId) => {
  const id = String(leagueId || "").toLowerCase();
  if (COMPETITIONS[id]) return COMPETITIONS[id];
  const code = CODES[id.slice(0, 3)];
  if (!code) return "";
  return code.includes("-") ? subdivision(code) : regional(code);
};

/**
 * What to open a shared line with: the country's flag, or the plain bullet when there
 * isn't one. Never both — a line that reads "• 🇳🇴" wastes the width the flag bought.
 */
export const flagBullet = (leagueId, fallback = "•") => flagFor(leagueId) || fallback;

/** Prefix a label with its flag, leaving the label alone when the league is unknown. */
export const withFlag = (leagueId, text) => {
  const flag = flagFor(leagueId);
  return flag ? `${flag} ${text}` : text;
};
