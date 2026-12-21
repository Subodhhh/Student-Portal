import { AUTH_API_URL } from "./api";

export async function loginStudent(login: string, password: string) {
  const response = await fetch(`${AUTH_API_URL}/auth/login`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    credentials: "include",
    cache: "no-store",
    body: JSON.stringify({
      login,
      password,
    }),
  });

  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail || "Login failed.");
  }

  return response.json();
}

export async function resetStudentPassword(
  token: string,
  newPassword: string,
  acceptPrivacy = false,
) {
  const response = await fetch(`${AUTH_API_URL}/auth/reset-password`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    cache: "no-store",
    body: JSON.stringify({
      token,
      new_password: newPassword,
      accept_privacy: acceptPrivacy,
    }),
  });

  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail || "Password reset failed.");
  }

  return response.json();
}

export async function forgotStudentPassword(email: string) {
  const response = await fetch(`${AUTH_API_URL}/auth/forgot-password`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    cache: "no-store",
    body: JSON.stringify({
      email,
    }),
  });

  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail || "Password reset request failed.");
  }

  return response.json();
}

export async function logoutStudent() {
  const response = await fetch(`${AUTH_API_URL}/auth/logout`, {
    method: "POST",
    credentials: "include",
    cache: "no-store",
  });

  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail || "Logout failed.");
  }

  return response.json();
}


export async function requestEmailChange(newEmail: string, currentPassword: string): Promise<string> {
  const response = await fetch(`${AUTH_API_URL}/auth/email-change/request`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    cache: "no-store",
    body: JSON.stringify({ new_email: newEmail, current_password: currentPassword }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(
      typeof detail === "string" ? detail
        : Array.isArray(detail) && detail[0]?.msg ? "Enter a valid email address."
          : "Could not start the email change.",
    );
  }
  return data.message;
}

export async function confirmEmailChange(token: string) {
  const response = await fetch(`${AUTH_API_URL}/auth/email-change/confirm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    cache: "no-store",
    body: JSON.stringify({ token }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.detail || "Could not confirm the email change.");
  return data as { message: string; email: string };
}
