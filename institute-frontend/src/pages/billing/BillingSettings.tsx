import { useState } from "react";
import { useAuth } from "../../auth/AuthContext";
import { Alert, Button, Card, Field, SelectField } from "../../components/ui";
import { useAction, useApi } from "../../hooks/useApi";
import { api } from "../../services/api";
import { currentYear, yearChoices } from "./shared";

type Values = Record<string, string>;

/** A small form over one saved object: the saved values fill the fields until the user types. */
function ValuesForm({ title, fields, saved, onSave, hint }: {
  title: string; hint?: string; fields: [string, string][]; saved: Values | null | undefined; onSave: (values: Values) => Promise<unknown>;
}) {
  const [edited, setEdited] = useState<Values>({});
  const [done, setDone] = useState(false);
  const act = useAction();
  const value = (name: string) => edited[name] ?? String(saved?.[name] ?? "");
  return (
    <Card>
      <h3>{title}</h3>
      {hint && <p className="muted small">{hint}</p>}
      {act.error && <Alert kind="error">{act.error}</Alert>}
      {done && <Alert kind="success">Saved.</Alert>}
      <div className="grid cols-2">
        {fields.map(([name, label]) => <Field key={name} label={label} value={value(name)} onChange={(e) => { setDone(false); setEdited({ ...edited, [name]: e.target.value }); }} />)}
      </div>
      <Button busy={act.busy} onClick={() => void act.run(async () => { await onSave(Object.fromEntries(fields.map(([n]) => [n, value(n).trim()]))); setDone(true); })}>Save</Button>
    </Card>
  );
}

const PROFILE: [string, string][] = [["legal_name", "Legal name"], ["gstin", "GSTIN (optional)"], ["address", "Address"], ["state_code", "GST state code (2 digits)"], ["invoice_email", "Email for invoices (optional)"]];
const ISSUER: [string, string][] = [["legal_name", "Legal name"], ["gstin", "GSTIN"], ["address", "Address"], ["state_code", "GST state code (2 digits)"], ["sac_code", "SAC code"], ["bank_account_name", "Bank account name"], ["bank_account_number", "Bank account number"], ["bank_ifsc", "IFSC"]];

/** Empty optional fields are sent as "not set". */
const withoutBlanks = (v: Values) => Object.fromEntries(Object.entries(v).filter(([, x]) => x !== ""));

export default function BillingSettings({ providerId }: { providerId: string }) {
  const { can } = useAuth();
  const superAdmin = can("billing.adjust");
  const platform = useApi<{ gst_rate: string | null; issuer: Values | null }>(superAdmin ? "/api/v1/billing/settings" : null);
  const profile = useApi<{ profile: Values | null }>(`/api/v1/providers/${providerId}/billing-profile`);
  const rules = useApi<{ academic_year_end: string; pause_grace_days: number; pause_exempt: boolean }>(`/api/v1/providers/${providerId}/billing-rules`);
  const sub = useApi<{ per_student: { academic_year: string; unit_price: string }[] }>(`/api/v1/providers/${providerId}/subscription`);
  const [rate, setRate] = useState({ academic_year: currentYear(), unit_price: "" });
  const [exempt, setExempt] = useState("");
  const act = useAction();
  const put = (path: string, body: unknown) => api(path, { method: "PUT", body });
  const url = `/api/v1/providers/${providerId}`;

  return (
    <div className="stack">
      <Card>
        <h3>Price per student</h3>
        {sub.data?.per_student.length ? sub.data.per_student.map((s) => <p key={s.academic_year}>{s.academic_year}: INR {s.unit_price} per student</p>) : <p className="muted">Not set for this institute.</p>}
        {act.error && <Alert kind="error">{act.error}</Alert>}
        {superAdmin && <>
          <div className="grid cols-2">
            <SelectField label="For academic year" value={rate.academic_year} onChange={(e) => setRate({ ...rate, academic_year: e.target.value })}>
              {yearChoices().map((y) => <option key={y}>{y}</option>)}
            </SelectField>
          </div>
          <Field label="Price of one student (INR, before GST)" inputMode="decimal" value={rate.unit_price} onChange={(e) => setRate({ ...rate, unit_price: e.target.value })} />
          <Button busy={act.busy} disabled={!rate.unit_price} onClick={() => void act.run(async () => {
            await api(`${url}/subscription`, { method: "POST", body: { ...rate, starts_on: `${rate.academic_year.slice(0, 4)}-04-01` } });
            sub.reload();
          })}>Set price</Button>
        </>}
      </Card>

      {can("billing.routine") && <ValuesForm key={`p-${providerId}`} title="Institute details on the invoice" fields={PROFILE} saved={profile.data?.profile}
        onSave={(v) => put(`${url}/billing-profile`, withoutBlanks(v))} />}
      {can("billing.routine") && <ValuesForm key={`y-${providerId}`} title="Academic year end" fields={[["academic_year_end", "Month-day, for example 03-31"]]} saved={rules.data as unknown as Values}
        onSave={async (v) => { await put(`${url}/billing-rules`, v); rules.reload(); }} />}
      {superAdmin && <>
        <Card>
          <h3>Pausing unrenewed students</h3>
          <p>Currently: {rules.data?.pause_exempt ? "this institute is never paused" : `paused ${rules.data?.pause_grace_days} days after the year ends`}.</p>
        </Card>
        <ValuesForm key={`g-${providerId}`} title="Change grace days" fields={[["pause_grace_days", "Grace days after year end"], ["reason", "Reason"]]} saved={rules.data as unknown as Values}
          onSave={async (v) => { await put(`${url}/billing-rules`, { pause_grace_days: Number(v.pause_grace_days), reason: v.reason }); rules.reload(); }} />
        <Card>
          <Field label="Reason for changing the exemption" value={exempt} onChange={(e) => setExempt(e.target.value)} />
          <Button variant="secondary" busy={act.busy} disabled={exempt.length < 5} onClick={() => void act.run(async () => { await put(`${url}/billing-rules`, { pause_exempt: !rules.data?.pause_exempt, reason: exempt }); setExempt(""); rules.reload(); })}>
            {rules.data?.pause_exempt ? "Start pausing again" : "Never pause this institute"}
          </Button>
        </Card>
        <ValuesForm title="Your company (invoice sender)" fields={ISSUER} saved={platform.data?.issuer} onSave={(v) => put("/api/v1/billing/settings", { issuer: v })} />
        <ValuesForm title="GST rate" hint="Confirm with your accountant. Invoices cannot be issued without it." fields={[["gst_rate", "GST rate (%)"]]} saved={platform.data as unknown as Values}
          onSave={(v) => put("/api/v1/billing/settings", { gst_rate: v.gst_rate })} />
      </>}
    </div>
  );
}
