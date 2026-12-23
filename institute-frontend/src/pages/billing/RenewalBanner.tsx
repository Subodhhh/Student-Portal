import { Link } from "react-router-dom";
import { Alert } from "../../components/ui";

export type RenewalDue = { provider_id: string; academic_year: string; next_year: string; year_end: string; pause_date: string; candidates: number; has_pending_request: boolean };

/** The dashboard question to an institute near (or past) the end of an academic year. It stays until the students are dealt with. */
export default function RenewalBanner({ due }: { due: RenewalDue[] }) {
  return (
    <>
      {due.map((d) => (
        <Alert kind="warn" key={`${d.provider_id}-${d.academic_year}`}>
          <strong>Do you want to continue your students for {d.next_year}?</strong> {d.candidates} student(s) of {d.academic_year} are not renewed.
          New tests stop for them after {d.pause_date}. {d.has_pending_request && "A request is waiting for confirmation. "}
          <Link to="/billing?tab=renewals">Open renewals</Link>
        </Alert>
      ))}
    </>
  );
}
