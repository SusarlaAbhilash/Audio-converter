let currentUser = null;
let authError = "";

function dispatchAuthReady() {
  window.dispatchEvent(new CustomEvent("studiovoice-auth-ready", {
    detail: { user: currentUser, error: authError }
  }));
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    credentials: "same-origin",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || body.message || "Authentication request failed.");
  return body;
}

async function refreshSession() {
  try {
    const result = await requestJson("/api/auth/session", { method: "GET" });
    currentUser = result.authenticated ? result.user : null;
    authError = "";
  } catch (error) {
    currentUser = null;
    authError = error?.message || "Could not check the sign-in session.";
  }
  dispatchAuthReady();
}

function readCookie(name) {
  const prefix = name + "=";
  const item = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : "";
}

window.SVAuth = {
  get currentUser() { return currentUser; },
  get error() { return authError; },

  async signInEmail(email, password) {
    const result = await requestJson("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password })
    });
    currentUser = result.user || null;
    authError = "";
    dispatchAuthReady();
    return currentUser;
  },

  async signOut() {
    await requestJson("/api/auth/logout", {
      method: "POST",
      headers: { "X-CSRF-Token": readCookie("sv_csrf") },
      body: "{}"
    });
    currentUser = null;
    authError = "";
    dispatchAuthReady();
  }
};

refreshSession();
