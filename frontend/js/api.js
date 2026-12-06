const TOKEN_KEY = "turfbook_token";
const USER_KEY = "turfbook_user";

function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

function getCurrentUser() {
  const raw = localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function saveAuth(token, user) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}

function clearAuth() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatINR(amount) {
  const num = Number(amount || 0);
  return `₹${num.toFixed(2)}`;
}

function formatDateTime(isoString) {
  if (!isoString) return "-";
  const d = new Date(isoString);
  return d.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function formatSlotWindow(startIso, endIso) {
  const s = new Date(startIso);
  const e = new Date(endIso);
  const opts = { hour: "2-digit", minute: "2-digit" };
  return `${s.toLocaleTimeString("en-IN", opts)} - ${e.toLocaleTimeString("en-IN", opts)}`;
}

async function apiFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  const token = getToken();
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(path, { ...options, headers });
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json")
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    const detail =
      typeof data === "object" && data !== null && data.detail
        ? Array.isArray(data.detail)
          ? data.detail.map((e) => e.msg || JSON.stringify(e)).join(", ")
          : data.detail
        : `Request failed (${response.status})`;
    const err = new Error(detail);
    err.status = response.status;
    throw err;
  }

  return data;
}

function showAlert(containerId, message, type = "info") {
  const el = document.getElementById(containerId);
  if (!el) return;
  if (!message) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = `<div class="alert alert-${escapeHtml(type)}">${escapeHtml(message)}</div>`;
}

function renderNavbar() {
  const nav = document.getElementById("navbar");
  if (!nav) return;

  const user = getCurrentUser();
  const isAdmin = user && user.role === "admin";

  nav.innerHTML = `
    <a class="brand" href="/index.html">TurfBook</a>
    <div class="nav-links">
      <a href="/index.html">Venues</a>
      ${user ? `<a href="/bookings.html">My Bookings</a>` : ""}
      ${isAdmin ? `<a href="/admin.html">Admin</a>` : ""}
      ${
        user
          ? `<span class="nav-user">${escapeHtml(user.name)} (${escapeHtml(user.role)})</span>
             <button class="btn btn-sm btn-secondary" id="logoutBtn" type="button">Logout</button>`
          : `<a class="btn btn-sm" href="/login.html">Login / Register</a>`
      }
    </div>
  `;

  const logoutBtn = document.getElementById("logoutBtn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", () => {
      clearAuth();
      window.location.href = "/login.html";
    });
  }
}

function requireLoginRedirect() {
  if (!getToken()) {
    const nextUrl = encodeURIComponent(window.location.pathname + window.location.search);
    window.location.href = `/login.html?next=${nextUrl}`;
    return false;
  }
  return true;
}

document.addEventListener("DOMContentLoaded", renderNavbar);
