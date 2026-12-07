import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { LogOut } from "lucide-react";
import { useAuth } from "@/context/AuthContext";

// Sign-in for the header. Renders nothing at all until the client id has arrived, so a
// site with sign-in unconfigured looks finished rather than broken — the button simply
// is not there, instead of being there and failing when tapped.
export default function SignIn({ compact = false }) {
  const { user, ready, clientId, signOut, renderButton } = useAuth();
  const slot = useRef(null);

  useEffect(() => { if (!user) renderButton(slot.current); }, [user, renderButton, clientId]);

  if (!ready) return null;

  // SIGNED IN IS ACCOUNTMENU'S JOB NOW, and this renders nothing rather than a second
  // avatar beside it. The account page is still one tap away — it is the first entry in
  // that menu — which matters because it is the only place a subscription can be
  // cancelled, and a cancel route you have to hunt for is barely a cancel route.
  //
  // THE SIGN-OUT BUTTON MOVED WITH IT, keeping `data-testid="sign-out"` so the tests that
  // pin "a signed-in reader can always leave" still find it.
  if (user) return null;

  // Google draws its own button into this node — it will not accept a styled one of ours.
  return <div ref={slot} data-testid="sign-in" className="min-h-[32px]" />;
}
