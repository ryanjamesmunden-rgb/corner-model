// ANYTHING ABOUT YOU, IN ONE PLACE TOP RIGHT.
//
// Saved games, your teams, your calendar, your record, your account — nine entries that
// used to sit in the header competing with the tools, as though "Evidence" and "My Teams"
// were the same kind of thing. They are not: one is a screen about football, the other is
// a screen about you, and the second belongs where every site puts it.
//
// IT IS THE AVATAR, NOT A WORD. Signed in, the trigger is the reader's own picture, which
// is what people look for. Signed out there is no avatar and no "yours", so this renders
// nothing at all and SignIn keeps the slot — a menu of pages that all require an account
// is a menu that can only explain why it is empty.
import { LogOut, User } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import NavMenu from "@/components/NavMenu";
import { YOURS, inYours, visible } from "@/lib/siteNav";
import { useLocation } from "react-router-dom";

export default function AccountMenu() {
  const { user, ready, signOut } = useAuth();
  const location = useLocation();
  if (!ready || !user) return null;

  const items = visible(YOURS, user);

  const trigger = (
    <>
      {user.picture ? (
        <img src={user.picture} alt="" referrerPolicy="no-referrer"
          className="h-6 w-6 rounded-full border border-border" />
      ) : (
        <span className="h-6 w-6 rounded-full bg-secondary border border-border
          flex items-center justify-center text-[11px] font-semibold">
          {(user.name || "?").slice(0, 1).toUpperCase()}
        </span>
      )}
      {/* The name is the confirmation that you are signed in AS somebody, which matters
          on a site where membership decides what the boards show. Hidden on a phone,
          where the avatar alone is the convention and the space is not there. */}
      <span className="hidden md:inline max-w-[110px] truncate text-xs text-muted-foreground">
        {user.name}
      </span>
    </>
  );

  return (
    <div className="flex items-center gap-1" data-testid="account-menu">
      <NavMenu
        items={items}
        trigger={trigger}
        align="right"
        active={inYours(location.pathname)}
        testId="nav-account"
      />
      {/* SIGN OUT STAYS OUTSIDE THE MENU. It is not a page and putting it in a list of
          destinations is how people leave by accident. */}
      <button onClick={signOut} title="Sign out" data-testid="sign-out"
        className="p-1.5 rounded-md text-muted-foreground hover:text-foreground
          hover:bg-white/5 transition-colors">
        <LogOut className="h-4 w-4" />
        <span className="sr-only">Sign out</span>
      </button>
    </div>
  );
}

export { User };
