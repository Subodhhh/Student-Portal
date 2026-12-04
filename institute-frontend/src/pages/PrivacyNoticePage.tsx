import { Link } from "react-router-dom";
import { Card } from "../components/ui";

// To be filled in by the operator before launch (they appear on the page exactly as written here).
const OPERATOR_NAME = "[Operator name — to be added]";
const CONTACT_EMAIL = "[Grievance contact email — to be added]";
const RETENTION_LOGS = "[retention period — to be confirmed by the operator]";

export function PrivacyNoticePage() {
  return (
    <div className="auth-wrap" style={{ alignItems: "flex-start" }}>
      <Card className="auth-card" style={{ maxWidth: 720, width: "100%" }}>
        <h1 className="auth-title">Privacy Notice</h1>
        <p className="muted small">For staff and administrators of the Institute Portal.</p>

        <h3>Who handles your data</h3>
        <p>
          {OPERATOR_NAME} runs this portal. For the students and staff of an institute, the institute decides why their data is
          used and {OPERATOR_NAME} handles it on the institute's behalf. For your own staff account, {OPERATOR_NAME} is responsible.
        </p>

        <h3>What the portal records about you</h3>
        <ul>
          <li>Your name, staff ID, email address and role, and your password in a scrambled (hashed) form nobody can read.</li>
          <li>An audit log of what you do in the portal (for example creating a student, changing a batch, publishing a test), with the time and your IP address.</li>
          <li>Sign-in events, including failed attempts, with the time and IP address.</li>
        </ul>

        <h3>Student data you handle</h3>
        <p>
          You can see students' names, contact details, enrollments, exam attempts and results as far as your role allows. Use
          it only for your institute's teaching and administration, and do not copy or share it outside the portal without a reason
          your institute can justify. Uploading students in bulk means you confirm your institute has the right to enrol them
          and to give them access.
        </p>

        <h3>What we do not collect</h3>
        <ul>
          <li>We do not ask for or record your location (no GPS, no latitude or longitude).</li>
          <li>We do not use advertising or analytics trackers, and we do not sell data.</li>
        </ul>

        <h3>Why</h3>
        <p>To run the portal, keep it secure, and keep a trustworthy record of who changed what, which also protects you.</p>

        <h3>How long we keep it</h3>
        <p>
          Account records are kept while your account is active. The audit log and sign-in events, including IP addresses, are kept
          for {RETENTION_LOGS}.
        </p>

        <h3>Your rights</h3>
        <p>
          You can ask to see, correct or erase your data, or raise a complaint. Write to {CONTACT_EMAIL}. You may also complain to
          the Data Protection Board of India.
        </p>

        <p><Link to="/login" className="small">Back to sign in</Link></p>
      </Card>
    </div>
  );
}
