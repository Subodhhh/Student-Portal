import { useEffect, useState } from "react";
import { PROFILE_API_URL } from "../../hooks/api";
import { requestEmailChange } from "../../hooks/authService";
import { getMyEnrollments } from "../../hooks/enrollmentService";
import "../../styles/ProfilePage.css";

type StudentProfile = {
  student_id: string;
  first_name: string;
  last_name: string;
  date_of_birth: string | null;
  phone: string | null;
  email: string;
};

function ProfilePage() {
  const [profile, setProfile] = useState<StudentProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [institutes, setInstitutes] = useState(0);
  const [emailDialog, setEmailDialog] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [emailBusy, setEmailBusy] = useState(false);
  const [emailError, setEmailError] = useState("");
  const [emailSent, setEmailSent] = useState("");

  const [formData, setFormData] = useState({
    first_name: "",
    last_name: "",
    date_of_birth: "",
    phone: "",
  });

  useEffect(() => {
    // only used to word the email-change warning; a failure just hides the extra line
    getMyEnrollments()
      .then((list: { provider: { provider_id: string } }[]) => setInstitutes(new Set(list.map((e) => e.provider.provider_id)).size))
      .catch(() => {});

    const loadProfile = async () => {
      try {
        const response = await fetch(`${PROFILE_API_URL}/profile`, {
          credentials: "include",
        });

        if (!response.ok) {
          const data = await response.json();
          throw new Error(data.detail || "Failed to load profile");
        }

        const data: StudentProfile = await response.json();

        setProfile(data);

        setFormData({
          first_name: data.first_name,
          last_name: data.last_name,
          date_of_birth: data.date_of_birth || "",
          phone: data.phone || "",
        });
      } catch (error) {
        setError(
          error instanceof Error
            ? error.message
            : "Failed to load profile"
        );
      } finally {
        setLoading(false);
      }
    };

    loadProfile();
  }, []);

  const handleChange = (
    event: React.ChangeEvent<HTMLInputElement>
  ) => {
    const { name, value } = event.target;

    setFormData((previous) => ({
      ...previous,
      [name]: value,
    }));
  };

  const handleEdit = () => {
    if (!profile) {
      return;
    }

    setFormData({
      first_name: profile.first_name,
      last_name: profile.last_name,
      date_of_birth: profile.date_of_birth || "",
      phone: profile.phone || "",
    });

    setEditing(true);
    setError("");
  };

  const handleCancel = () => {
    if (!profile) {
      return;
    }

    setFormData({
      first_name: profile.first_name,
      last_name: profile.last_name,
      date_of_birth: profile.date_of_birth || "",
      phone: profile.phone || "",
    });

    setEditing(false);
    setError("");
  };

  const openEmailDialog = () => {
    setNewEmail("");
    setCurrentPassword("");
    setEmailError("");
    setEmailSent("");
    setEmailDialog(true);
  };

  const handleEmailChange = async () => {
    setEmailBusy(true);
    setEmailError("");
    try {
      setEmailSent(await requestEmailChange(newEmail.trim(), currentPassword));
      setCurrentPassword("");
    } catch (err) {
      setEmailError(err instanceof Error ? err.message : "Could not start the email change.");
    } finally {
      setEmailBusy(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setError("");

    try {
      const response = await fetch(`${PROFILE_API_URL}/profile`, {
        method: "PUT",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          first_name: formData.first_name,
          last_name: formData.last_name,
          date_of_birth: formData.date_of_birth || null,
          phone: formData.phone || null,
        }),
      });

      const data = await response.json().catch(() => null);

      if (!response.ok) {
        const detail = data?.detail;
        throw new Error(
          typeof detail === "string"
            ? detail
            : Array.isArray(detail) && detail[0]?.msg
              ? `${detail[0].loc?.[detail[0].loc.length - 1] ?? "Field"}: ${detail[0].msg}`
              : "Failed to update profile"
        );
      }

      setProfile(data);
      setEditing(false);
    } catch (error) {
      setError(
        error instanceof Error
          ? error.message
          : "Failed to update profile"
      );
    } finally {
      setSaving(false);
    }
  };

  const formatDate = (date: string | null) => {
    if (!date) {
      return "Not provided";
    }

    return new Date(date).toLocaleDateString("en-IN", {
      day: "numeric",
      month: "long",
      year: "numeric",
    });
  };

  if (loading) {
    return (
      <div className="profile-page">
        <section className="profile-card">
          <p>Loading profile...</p>
        </section>
      </div>
    );
  }

  if (error && !profile) {
    return (
      <div className="profile-page">
        <section className="profile-card">
          <p>Unable to load your profile.</p>
          <p>{error}</p>
        </section>
      </div>
    );
  }

  if (!profile) {
    return null;
  }

  const fullName = `${profile.first_name} ${profile.last_name}`;

  const avatarLetter = profile.first_name
    ? profile.first_name.charAt(0).toUpperCase()
    : "S";

  return (
    <div className="profile-page">
      <section className="profile-card">
        <div className="profile-card-header">
          <div className="profile-avatar">{avatarLetter}</div>

          <div>
            <h2>{fullName}</h2>
            <p>Student ID: {profile.student_id}</p>
          </div>

          {!editing && (
            <button onClick={handleEdit}>
              Edit Profile
            </button>
          )}
        </div>

        <div className="profile-divider" />

        {editing ? (
          <div className="profile-details">
            <div className="profile-field">
              <span>First Name</span>
              <input
                type="text"
                name="first_name"
                value={formData.first_name}
                onChange={handleChange}
              />
            </div>

            <div className="profile-field">
              <span>Last Name</span>
              <input
                type="text"
                name="last_name"
                value={formData.last_name}
                onChange={handleChange}
              />
            </div>

            <div className="profile-field">
              <span>Email</span>
              <strong>{profile.email}</strong>
              <button type="button" onClick={openEmailDialog}>Change email</button>
            </div>

            <div className="profile-field">
              <span>Mobile Number</span>
              <input
                type="tel"
                name="phone"
                value={formData.phone}
                onChange={handleChange}
              />
            </div>

            <div className="profile-field">
              <span>Date of Birth</span>
              <input
                type="date"
                name="date_of_birth"
                value={formData.date_of_birth}
                onChange={handleChange}
              />
            </div>

            {error && (
              <p className="profile-error">
                {error}
              </p>
            )}

            <div className="profile-actions">
              <button
                type="button"
                onClick={handleSave}
                disabled={saving}
              >
                {saving ? "Saving..." : "Save Changes"}
              </button>

              <button
                type="button"
                onClick={handleCancel}
                disabled={saving}
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="profile-details">
            <div className="profile-field">
              <span>Full Name</span>
              <strong>{fullName}</strong>
            </div>

            <div className="profile-field">
              <span>Student ID</span>
              <strong>{profile.student_id}</strong>
            </div>

            <div className="profile-field">
              <span>Email</span>
              <strong>{profile.email}</strong>
            </div>

            <div className="profile-field">
              <span>Mobile Number</span>
              <strong>{profile.phone || "Not provided"}</strong>
            </div>

            <div className="profile-field">
              <span>Date of Birth</span>
              <strong>
                {formatDate(profile.date_of_birth)}
              </strong>
            </div>
          </div>
        )}
      </section>

      {emailDialog && (
        <div className="email-dialog-backdrop" role="presentation">
          <div className="email-dialog" role="dialog" aria-modal="true" aria-labelledby="email-dialog-title">
            <h3 id="email-dialog-title">Change your email address?</h3>
            {emailSent ? (
              <>
                <p>{emailSent}</p>
                <p>Until you open it, you keep signing in with {profile.email}.</p>
                <div className="profile-actions">
                  <button type="button" onClick={() => setEmailDialog(false)}>Close</button>
                </div>
              </>
            ) : (
              <>
                <p>
                  We will send a confirmation link to the new address. After you open it, the old address stops
                  working for sign-in and password-reset emails.
                </p>
                {institutes > 1 && (
                  <p className="email-dialog-warning">
                    You are enrolled with {institutes} institutes. The new email replaces the old one for all of them;
                    an institute that still has your old email on its own lists may not find you.
                  </p>
                )}
                <div className="profile-field">
                  <span>New email</span>
                  <input type="email" autoComplete="email" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} />
                </div>
                <div className="profile-field">
                  <span>Current password</span>
                  <input type="password" autoComplete="current-password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} />
                </div>
                {emailError && <p className="profile-error">{emailError}</p>}
                <div className="profile-actions">
                  <button type="button" onClick={handleEmailChange} disabled={emailBusy || !newEmail.trim() || !currentPassword}>
                    {emailBusy ? "Sending..." : "Send confirmation link"}
                  </button>
                  <button type="button" onClick={() => setEmailDialog(false)} disabled={emailBusy}>Cancel</button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default ProfilePage;