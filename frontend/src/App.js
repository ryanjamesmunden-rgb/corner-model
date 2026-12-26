import "@/App.css";
import ErrorBoundary from "@/components/ErrorBoundary";
import { Suspense } from "react";
import { lazyRoute } from "@/lib/lazyRoute";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { Toaster } from "sonner";
import Layout from "@/components/Layout";
import { AuthProvider } from "@/context/AuthContext";
import { PrefsProvider } from "@/context/PrefsContext";
import { VisitClockProvider } from "@/context/VisitClockContext";
import VisitGate from "@/components/VisitGate";
import { Analytics } from "@vercel/analytics/react";

// Each route is its own chunk: landing on the Scanner shouldn't download and parse
// Streaks and the fixture detail page before it can paint.
//
// lazyRoute, not React's lazy: a tab left open across a deploy asks for chunk names that
// no longer exist, gets the SPA's index.html back as a 404 body, and throws trying to
// parse HTML as JavaScript. That looks like the whole site being down when it is working
// for everyone who arrives fresh. lazyRoute reloads once, which is the entire fix.
const Browse = lazyRoute(() => import("@/pages/Browse"));
const Evidence = lazyRoute(() => import("@/pages/Evidence"));
const Dashboard = lazyRoute(() => import("@/pages/Dashboard"));
const Scanner = lazyRoute(() => import("@/pages/Scanner"));
const Streaks = lazyRoute(() => import("@/pages/Streaks"));
const QuickScan = lazyRoute(() => import("@/pages/QuickScan"));
const Combined = lazyRoute(() => import("@/pages/Combined"));
const Verified = lazyRoute(() => import("@/pages/Verified"));
const FixtureDetail = lazyRoute(() => import("@/pages/FixtureDetail"));
const TeamDetail = lazyRoute(() => import("@/pages/TeamDetail"));
const LeagueDetail = lazyRoute(() => import("@/pages/LeagueDetail"));
const Ask = lazyRoute(() => import("@/pages/Ask"));
const Join = lazyRoute(() => import("@/pages/Join"));
const Account = lazyRoute(() => import("@/pages/Account"));
const FaqPage = lazyRoute(() => import("@/pages/FaqPage"));
const TipPage = lazyRoute(() => import("@/pages/TipPage"));
const Saved = lazyRoute(() => import("@/pages/Saved"));
const FormGraph = lazyRoute(() => import("@/pages/FormGraph"));
const MyTeams = lazyRoute(() => import("@/pages/MyTeams"));
const Calendar = lazyRoute(() => import("@/pages/Calendar"));
const WeekCardPage = lazyRoute(() => import("@/pages/WeekCard"));
const ReviewPage = lazyRoute(() => import("@/pages/Review"));
const Bets = lazyRoute(() => import("@/pages/Bets"));
const Results = lazyRoute(() => import("@/pages/Results"));
const Projections = lazyRoute(() => import("@/pages/Projections"));

const RouteFallback = () => (
  <div className="py-20 text-center text-muted-foreground animate-pulse font-mono-data text-sm">
    Loading…
  </div>
);

// Suspense sits inside Layout, not around the router: the header, nav and league
// picker stay painted while a route chunk loads, and only the content area swaps.
const page = (Component) => (
  <Layout>
    <Suspense fallback={<RouteFallback />}>
      <Component />
    </Suspense>
  </Layout>
);

// A FREE TOOL, BEHIND THE FIFTEEN-MINUTE LOOK.
//
// WHICH ROUTES ARE GATED IS DECIDED HERE AND NOWHERE ELSE, next to the routes themselves,
// so the clock cannot drift out of step with the pages it is rationing. VisitGate
// registers with the clock while it is mounted; the clock has no route list of its own.
//
// WHAT IS DELIBERATELY NOT IN THIS LIST, and the reason is traffic rather than
// generosity: /, /fixture/:id, /team/:id, /league/:id and /evidence stay open to
// everybody, for ever. They are what Google indexes and what every link posted in
// Telegram points at. Gating them would wall off the search traffic that feeds the funnel
// and break the tip links for any member who had not signed in on that device — the
// visitor reading one fixture page is the top of the funnel, not somebody to charge.
//
// WHAT IS NOT HERE EITHER, for the opposite reason: Scanner, Bets and the EV board are
// paid, and paid means the SERVER refuses them with a 402 and sends no rows. This gate is
// cosmetic — the data has already arrived in the browser — so it is never the thing
// standing between a non-member and the paid product.
const gated = (Component, title, blurb) => (
  <Layout>
    <Suspense fallback={<RouteFallback />}>
      <VisitGate title={title} blurb={blurb}>
        <Component />
      </VisitGate>
    </Suspense>
  </Layout>
);

function AppRouter() {
  return (
    // OUTERMOST CATCH. Anything that throws below this shows a panel instead of
    // unmounting the app — see components/ErrorBoundary. Individual boards wrap
    // themselves too, so a broken board loses its own panel rather than its page.
    <ErrorBoundary label="This page">
    <Routes>
      {/* THE LANDING PAGE. It was /scanner, which answers "what should I bet" — a good
          question, and not the one somebody arriving has. The index comes first now and
          Value Finder keeps its own page. */}
      <Route path="/" element={page(Browse)} />
      <Route path="/dashboard" element={gated(Dashboard,
        "Your dashboard needs an account",
        "Starred games, tracked teams and the day's board in one place — all of it tied to an account, which is why this is where the free look ends.")} />
      <Route path="/scanner" element={page(Scanner)} />
      <Route path="/quick-scan" element={gated(QuickScan,
        "Quick Scan is for members and signed-in readers",
        "Every fixture in the window scored on one line at a time, so you can see in a glance which games are worth opening.")} />
      <Route path="/combined" element={gated(Combined,
        "The combined board is for members and signed-in readers",
        "Form, streak and model agreement in one table — the board the 5u picks come off.")} />
      <Route path="/verified" element={page(Verified)} />
      <Route path="/streaks" element={gated(Streaks,
        "The streak finder is for members and signed-in readers",
        "Every team in the database on a live run at a corner line, filterable by length and market, with the model's price beside each one.")} />
      <Route path="/saved" element={page(Saved)} />
      <Route path="/form" element={page(FormGraph)} />
      <Route path="/my-teams" element={page(MyTeams)} />
      <Route path="/calendar" element={page(Calendar)} />
      {/* The month grid next door answers "when do my teams play". This is the
          other half of the same question: given a day, what is on and what is
          the bet. Separate routes because they are different time scales and
          one page doing both fights for the same screen. */}
      <Route path="/week-card" element={gated(WeekCardPage,
        "Today's card is for members and signed-in readers",
        "The day's fixtures in kick-off order with both sides priced — the list the EV channel is built from.")} />
      {/* Played games keep their prices. The boards drop a fixture at kick-off;
          this is where it goes instead. */}
      <Route path="/review" element={page(ReviewPage)} />
      <Route path="/bets" element={page(Bets)} />
      <Route path="/results" element={page(Results)} />
      {/* PUBLIC. It lists no pick and names no team — it is the model's own
          percentages checked against what happened, which is the one thing worth
          showing somebody who has not signed up for anything yet. */}
      <Route path="/evidence" element={page(Evidence)} />
      <Route path="/fixture/:id" element={page(FixtureDetail)} />
      <Route path="/team/:id" element={page(TeamDetail)} />
      <Route path="/league/:id" element={page(LeagueDetail)} />
      <Route path="/ask" element={page(Ask)} />
      <Route path="/projections" element={page(Projections)} />
      <Route path="/account" element={page(Account)} />
      {/* Deliberately OUTSIDE page(): the subscription page is for people who are not
          members yet, so it carries no app chrome — no league switcher, no nav to
          sections that presume you already know what this is. */}
      <Route path="/join" element={
        <Suspense fallback={<RouteFallback />}><Join /></Suspense>
      } />
      {/* Outside page() for the same reason as /join: whoever is reading this may not
          have paid yet, and app chrome above "how do I cancel" is noise. */}
      <Route path="/faq" element={
        <Suspense fallback={<RouteFallback />}><FaqPage /></Suspense>
      } />
      {/* Outside page() too: a tip link is posted in the Telegram channels and opened
          by people who only want to pay and go. */}
      <Route path="/tip" element={
        <Suspense fallback={<RouteFallback />}><TipPage /></Suspense>
      } />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </ErrorBoundary>
  );
}

function App() {
  // NOTHING CLEARS lazyRoute's GUARD, and the first version of this clearing it here is
  // why: App mounts BEFORE a lazy route resolves, so every reload wiped the guard on the
  // way past and the next failure found it unset — 328 page loads in 20 seconds against
  // a chunk that never came back. The guard is a timestamp now and expires on its own.
  return (
    <div className="App">
      <AuthProvider>
        {/* OUTSIDE THE ROUTER, because the accent has to be on the document before the
            first page paints — a reader who chose rose should not see a cyan flash on
            every navigation. PrefsContext reads storage synchronously for the same
            reason. */}
        <PrefsProvider>
          {/* INSIDE AuthProvider, because signing in is what stops the clock, and OUTSIDE
              the router, because the budget is spent across a visit rather than per page
              — a reader moving between Streaks and Quick Scan is on one visit, and a
              clock remounted by the router would restart on every navigation. */}
          <VisitClockProvider>
            <BrowserRouter>
              <AppRouter />
              <Toaster theme="dark" position="top-right" richColors />
            </BrowserRouter>
          </VisitClockProvider>
        </PrefsProvider>
      </AuthProvider>
      <Analytics />
    </div>
  );
}

export default App;
