import { Link } from "react-router-dom";
import { teamHref } from "@/lib/teamPage";

// A TEAM NAME THAT GOES WHERE IT LOOKS LIKE IT GOES.
//
// Every board here names two sides and links to the fixture between them. The names
// themselves were plain text, which is the most clicked-looking thing on the page going
// nowhere. This makes them links to /team/:id — and, crucially, degrades to plain text
// when there is no id, because a cursor that changes over something inert is worse than
// text that never promised anything.
//
// It is deliberately NOT styled as a link by default: on the fixture title the names are
// the headline, and underlining them would turn a heading into a pair of buttons. The hover
// colour is the whole affordance, same as the fixture rows on every board.

export default function TeamLink({ teamId, name, className = "", testId }) {
  const href = teamHref(teamId);
  if (!href || !name) {
    return <span className={className}>{name}</span>;
  }
  return (
    <Link to={href} data-testid={testId || `team-link-${teamId}`}
      title={`${name} — venue splits and what they have coming up`}
      className={`hover:text-primary transition-colors ${className}`}>
      {name}
    </Link>
  );
}
