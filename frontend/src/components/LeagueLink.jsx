import { Link } from "react-router-dom";
import { leagueHref } from "@/lib/leaguePage";

// A LEAGUE NAME THAT GOES WHERE IT LOOKS LIKE IT GOES.
//
// The sibling of TeamLink, and it exists for the same reason. On a fixture header the
// league name sits directly beside two team names that ARE links, so the one piece of
// plain text in that line read as the broken one. This makes it a link to /league/:id —
// and degrades to plain text when there is no id, because a cursor that changes over
// something inert is worse than text that never promised anything.
//
// It is deliberately NOT underlined. These names appear in small grey subtitle lines, and
// underlining would make the subtitle louder than the heading above it; the hover colour
// is the whole affordance, as it is on every board row here.

export default function LeagueLink({ leagueId, name, className = "", testId }) {
  const href = leagueHref(leagueId);
  if (!href || !name) {
    return <span className={className}>{name}</span>;
  }
  return (
    <Link to={href} data-testid={testId || `league-link-${leagueId}`}
      title={`${name} — corners won across the league, and what is on`}
      className={`hover:text-primary transition-colors ${className}`}>
      {name}
    </Link>
  );
}
