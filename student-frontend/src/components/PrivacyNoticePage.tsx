import { Link } from "react-router-dom";
import "../styles/PrivacyNoticePage.css";

// Keep PRIVACY_NOTICE_VERSION equal to PRIVACY_NOTICE_VERSION in student-authentication-service/app/routes/auth.py: that is the
// version recorded when a student accepts the notice. Change both whenever the text below changes in a way students must re-accept.
export const PRIVACY_NOTICE_VERSION = "2026-12-04";

// To be filled in by the operator before launch (they appear on the page exactly as written here).
const OPERATOR_NAME = "[Operator name — to be added]";
const CONTACT_EMAIL = "[Grievance contact email — to be added]";
const RETENTION_LOGS = "[retention period — to be confirmed by the operator]";

export default function PrivacyNoticePage() {
  return (
    <div className="privacy-page">
      <article className="privacy-card">
        <h1>Privacy Notice</h1>
        <p className="privacy-meta">Version {PRIVACY_NOTICE_VERSION}</p>

        <h2>Who handles your data</h2>
        <p>
          Your institute enrolled you and decides why your data is used. {OPERATOR_NAME} runs this portal for your institute
          and handles your data on the institute's behalf.
        </p>

        <h2>What we collect</h2>
        <ul>
          <li>Your name, Student ID, email address, phone number, class and academic year, and (only if you add it) your date of birth.</li>
          <li>Your enrollment: the institute, branch and batches you belong to.</li>
          <li>Your password, stored only in a scrambled (hashed) form that nobody can read.</li>
          <li>Your exam activity: answers, time taken, marks, rank, and exam-integrity events such as leaving the exam tab or window, or exiting full screen, with the time they happened.</li>
          <li>Your IP address, which our servers see whenever you use the portal. We use it to protect your account, for example to limit repeated sign-in attempts. It also appears in standard server logs.</li>
        </ul>

        <h2>What we do not collect</h2>
        <ul>
          <li>We do not ask for or record your location (no GPS, no latitude or longitude).</li>
          <li>We do not use advertising or analytics trackers, and we do not sell your data.</li>
          <li>We do not use your data to show you advertisements or to profile you for marketing.</li>
        </ul>

        <h2>Why we use it</h2>
        <ul>
          <li>To run your account, enrollment, exams, results and rankings.</li>
          <li>To keep the portal secure and exams fair, including investigating suspected misuse.</li>
          <li>To send you account emails, such as the link to set or reset your password.</li>
        </ul>

        <h2>Who can see it</h2>
        <p>
          Your institute's authorised staff can see your enrollment, exam attempts and results. {OPERATOR_NAME} staff can access
          data only to run and secure the service. We share it with others only when the law requires it.
        </p>

        <h2>Students under 18</h2>
        <p>
          If you are under 18, your parent or guardian should read this notice with you. Your institute is responsible for
          obtaining their permission where the law requires it.
        </p>

        <h2>How long we keep it</h2>
        <p>
          Account, exam and result records are kept while you are enrolled, and afterwards for as long as your institute or the
          law requires. Security logs, including IP addresses, are kept for {RETENTION_LOGS}.
        </p>

        <h2>Your rights</h2>
        <p>
          You can ask to see your data, correct it, or have it erased, and you can withdraw your permission or raise a complaint.
          Write to {CONTACT_EMAIL} or ask your institute. You may also complain to the Data Protection Board of India.
        </p>

        <h2>Changes</h2>
        <p>If this notice changes in a way that matters, the version above changes and we will tell you.</p>

        <p>
          <Link to="/login" className="privacy-back">Back to Login</Link>
        </p>
      </article>
    </div>
  );
}
