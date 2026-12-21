import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import "../styles/ResetPasswordPage.css";
import { confirmEmailChange } from "../hooks/authService";

// The link in the email lands here; the change happens on this POST (not on the GET), so mail scanners that open links cannot trigger it.
export default function ConfirmEmailPage() {
  const token = useSearchParams()[0].get("token") || "";
  const [state, setState] = useState<{ ok: boolean; text: string } | null>(token ? null : { ok: false, text: "Invalid or missing confirmation link." });

  useEffect(() => {
    if (!token) return;
    let live = true;
    confirmEmailChange(token)
      .then((r) => live && setState({ ok: true, text: `${r.message} Sign in with ${r.email} from now on.` }))
      .catch((e) => live && setState({ ok: false, text: e instanceof Error ? e.message : "Could not confirm the email change." }));
    return () => { live = false; };
  }, [token]);

  return (
    <div className="reset-page">
      <div className="reset-card">
        <h1>Confirm New Email</h1>
        {!state && <p>Confirming your new email address...</p>}
        {state && <p className={state.ok ? "login-success" : "login-error"}>{state.text}</p>}
        <Link to="/login" className="back-to-login-link">Back to Login</Link>
      </div>
    </div>
  );
}
