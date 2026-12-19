// THE TWO MENUS THAT ABSORBED THIRTEEN NAV ENTRIES.
//
// siteNav.js decides what goes where and why. This draws it: one panel component used
// twice, as More (tools everybody shares) and as the account menu (anything about you).
//
// EVERY ENTRY CARRIES ITS ONE-LINE NOTE. A menu of thirteen bare words is the same wall
// as a header of sixteen bare words, moved somewhere less visible. The note is what lets
// somebody pick without opening three pages to find out what they are.
//
// CLOSES ON OUTSIDE CLICK, ESCAPE AND ON NAVIGATING. The third is the one that gets
// forgotten: without it the panel stays open over the page it just sent you to.
import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  Activity, Bell, CalendarDays, ChevronDown, Flame, Globe, History, Layers,
  LayoutDashboard, MessageSquare, Radar, Receipt, ShieldCheck, Star, TrendingUp,
  Trophy, User, Zap,
} from "lucide-react";

// siteNav stores icons by NAME rather than importing lucide itself, so the nav data stays
// a plain testable module with no React in it.
const ICONS = {
  Activity, Bell, CalendarDays, Flame, Globe, History, Layers, LayoutDashboard,
  MessageSquare, Radar, Receipt, ShieldCheck, Star, TrendingUp, Trophy, User, Zap,
};

export function NavIcon({ name, className }) {
  const I = ICONS[name] || Globe;
  return <I className={className} aria-hidden="true" />;
}

export default function NavMenu({
  items, label, icon, active, align = "left", testId, trigger, onNavigate,
}) {
  const [open, setOpen] = useState(false);
  const wrap = useRef(null);
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    if (!open) return undefined;
    const away = (e) => { if (!wrap.current?.contains(e.target)) setOpen(false); };
    const key = (e) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", key);
    };
  }, [open]);

  // THE ONE THAT GETS FORGOTTEN: close when the route changes, or the panel sits open
  // over the page it just sent you to.
  useEffect(() => { setOpen(false); }, [location.pathname]);

  if (!items?.length) return null;

  const go = (to) => {
    setOpen(false);
    onNavigate?.(to);
    navigate(to);
  };

  return (
    <div ref={wrap} className="relative" data-testid={testId}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="menu"
        data-testid={`${testId}-trigger`}
        className={`flex items-center gap-1.5 px-2 sm:px-3 py-1.5 sm:py-2 rounded-md text-sm
          font-medium transition-colors duration-150 ${
            active || open
              ? "bg-secondary text-foreground"
              : "text-muted-foreground hover:text-foreground hover:bg-white/5"}`}
      >
        {trigger || (
          <>
            {icon && <NavIcon name={icon} className="h-4 w-4" />}
            <span>{label}</span>
          </>
        )}
        <ChevronDown className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`}
          aria-hidden="true" />
      </button>

      {open && (
        <div
          role="menu"
          data-testid={`${testId}-panel`}
          className={`absolute top-full z-50 mt-1 w-[17rem] max-w-[calc(100vw-1.5rem)]
            rounded-lg border border-border bg-card p-1.5 shadow-xl
            ${align === "right" ? "right-0" : "left-0"}`}
        >
          {items.map((i) => {
            const here = location.pathname === i.to;
            return (
              <button
                key={i.to}
                role="menuitem"
                onClick={() => go(i.to)}
                data-testid={`navmenu-item-${i.to.slice(1) || "home"}`}
                className={`w-full flex items-start gap-2.5 rounded-md px-2 py-1.5 text-left
                  transition-colors ${here ? "bg-secondary" : "hover:bg-white/5"}`}
              >
                <NavIcon name={i.icon}
                  className={`h-4 w-4 mt-0.5 shrink-0 ${here ? "text-primary" : "text-muted-foreground"}`} />
                <span className="min-w-0">
                  <span className={`block text-sm leading-tight ${here ? "text-foreground font-medium" : "text-foreground"}`}>
                    {i.label}
                  </span>
                  {/* The note is the point — see the header of this file. */}
                  {i.note && (
                    <span className="block text-[11px] leading-snug text-muted-foreground">
                      {i.note}
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
