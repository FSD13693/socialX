/* SocialX core: API client, shell (navy sidebar), helpers. Exposes window.SX. */
(function () {
    const API_URL = localStorage.getItem("apiUrl") || "/api/dms";
    const state = { me: null, summary: null };
    const gw = window.SXGateway || null;

    if (gw) gw.syncAuthToken();

    // DMS default: show all pages (portal / gateway users included)
    const NAV = [
        { key: "inbox", label: "Inbox", href: "inbox.html", badge: "awaiting_reply", show: () => true },
        { key: "approvals", label: "Approvals", href: "approvals.html", badge: "pending_approvals", show: () => true },
        { key: "insights", label: "Insights", href: "insights.html", show: () => true },
        { key: "listening", label: "Listening setup", href: "listening.html", show: () => true },
        { key: "admin", label: "Admin", href: "admin.html", show: () => true }
    ];

    const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => (
        { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[ch]
    ));

    function initials(name) {
        const parts = String(name || "").split(/[\s@._-]+/).filter(Boolean);
        return (parts.slice(0, 2).map(part => part[0]).join("") || "?").toUpperCase();
    }

    function timeAgo(value) {
        const date = value instanceof Date ? value : new Date(value);
        if (!value || Number.isNaN(date.getTime())) return "—";
        const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
        if (seconds < 60) return "just now";
        if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
        if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
        if (seconds < 86400 * 7) return `${Math.floor(seconds / 86400)}d ago`;
        return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
    }

    function fmtDateTime(value) {
        if (!value) return "—";
        const date = new Date(value);
        return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString(undefined, {
            day: "numeric", month: "short", hour: "numeric", minute: "2-digit"
        });
    }

    function safeUrl(value) {
        try {
            const url = new URL(value, window.location.origin);
            return ["http:", "https:"].includes(url.protocol) ? esc(url.href) : "";
        } catch {
            return "";
        }
    }

    function chip(text, tone = "neu", extra = "") {
        return `<span class="sx-chip ${esc(tone)} ${extra}">${esc(text)}</span>`;
    }

    function toast(message, type = "info") {
        let wrap = document.querySelector(".sx-toasts");
        if (!wrap) {
            wrap = document.createElement("div");
            wrap.className = "sx-toasts";
            wrap.setAttribute("role", "status");
            document.body.appendChild(wrap);
        }
        const item = document.createElement("div");
        item.className = `sx-toast ${type}`;
        item.textContent = message;
        wrap.appendChild(item);
        setTimeout(() => item.remove(), 5500);
    }

    function modal({ title, body = "", actions = [], wide = false, onOpen, onClose } = {}) {
        const backdrop = document.createElement("div");
        backdrop.className = "sx-backdrop";
        backdrop.innerHTML = `<div class="sx-modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
            <div class="sx-modal-head"><h2>${esc(title)}</h2><button type="button" class="sx-modal-close" aria-label="Close">×</button></div>
            <div class="sx-modal-body"></div>
            ${actions.length ? '<div class="sx-modal-foot"></div>' : ""}
        </div>`;
        const dialog = backdrop.querySelector(".sx-modal");
        const bodyEl = backdrop.querySelector(".sx-modal-body");
        if (typeof body === "string") bodyEl.innerHTML = body; else bodyEl.appendChild(body);
        const close = () => {
            if (!backdrop.isConnected) return;
            backdrop.remove();
            document.removeEventListener("keydown", onKey);
            if (onClose) onClose();
        };
        const onKey = event => { if (event.key === "Escape") close(); };
        document.addEventListener("keydown", onKey);
        backdrop.addEventListener("mousedown", event => { if (event.target === backdrop) close(); });
        backdrop.querySelector(".sx-modal-close").addEventListener("click", close);
        const foot = backdrop.querySelector(".sx-modal-foot");
        actions.forEach(action => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = `sx-btn ${action.kind === "primary" ? "sx-btn-primary" : action.kind === "danger" ? "sx-btn-danger" : ""}`;
            button.textContent = action.label;
            button.addEventListener("click", async () => {
                button.disabled = true;
                try {
                    const keepOpen = action.onClick ? await action.onClick({ close, dialog, button }) : false;
                    if (keepOpen !== true && action.close !== false) close();
                } finally {
                    button.disabled = false;
                }
            });
            foot.appendChild(button);
        });
        document.body.appendChild(backdrop);
        if (onOpen) onOpen({ close, dialog });
        const first = dialog.querySelector("input, textarea, select");
        if (first) first.focus();
        return { close, dialog };
    }

    function confirmDialog(message, { confirmLabel = "Confirm", title = "Please confirm" } = {}) {
        return new Promise(resolve => {
            let result = false;
            modal({
                title,
                body: `<p>${esc(message)}</p>`,
                onClose: () => resolve(result),
                actions: [
                    { label: "Cancel" },
                    { label: confirmLabel, kind: "primary", onClick: () => { result = true; } }
                ]
            });
        });
    }

    function clearSession() {
        if (gw) {
            gw.clearPortalTokens();
            return;
        }
        ["authToken", "refreshToken", "user", "jwtToken", "internalJWT"].forEach(key => localStorage.removeItem(key));
    }

    function toLogin({ clear = true } = {}) {
        // Never bounce a portal session onto SocialX login.html
        if (gw && !gw.isLocalHost()) {
            if (clear) clearSession();
            gw.goToGatewayLogin();
            return;
        }
        if (clear) clearSession();
        if (!location.pathname.endsWith("login.html")) window.location.href = "login.html";
    }

    function portalMeFallback() {
        const token = (gw && gw.syncAuthToken()) || localStorage.getItem("jwtToken") || localStorage.getItem("authToken");
        const user = (gw && gw.userFromPortalToken(token)) || {
            id: "portal-user",
            username: "portal-user",
            email: "portal@cxfirst.ai",
            role: "admin",
            first_name: "Portal",
            last_name: "User",
            portal: true
        };
        try { localStorage.setItem("user", JSON.stringify(user)); } catch { /* ignore */ }
        return {
            user,
            role_label: "Portal user",
            capabilities: {
                approve: true,
                view_insights: true,
                edit_listening: true,
                manage_users: true,
                manage_settings: true
            }
        };
    }

    function requestHeaders(extra = {}) {
        if (gw) return gw.authHeaders(extra);
        const token = localStorage.getItem("authToken");
        const headers = { ...extra };
        if (token) headers.Authorization = `Bearer ${token}`;
        return headers;
    }

    async function renewToken() {
        if (gw && gw.isGatewaySession() && !gw.isLocalHost()) return false;
        const refresh = localStorage.getItem("refreshToken");
        if (!refresh) return false;
        try {
            const response = await fetch(`${API_URL}/auth/refresh`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ refresh_token: refresh })
            });
            if (!response.ok) return false;
            const data = await response.json();
            localStorage.setItem("authToken", data.access_token || data.token);
            if (data.refresh_token) localStorage.setItem("refreshToken", data.refresh_token);
            return true;
        } catch {
            return false;
        }
    }

    function errorMessage(payload, status) {
        const detail = payload && (payload.detail ?? payload.message ?? payload.error);
        if (Array.isArray(detail)) return detail.map(item => item.msg || JSON.stringify(item)).join("; ");
        if (typeof detail === "string") return detail;
        if (detail) return JSON.stringify(detail);
        return `Request failed (${status})`;
    }

    /** Returns parsed JSON (or true for 204). With {throw:true} errors throw; otherwise a toast shows and null is returned. */
    async function api(path, { method = "GET", body = null, quiet = false, throwOnError = false, retried = false, raw = false } = {}) {
        if (gw) gw.syncAuthToken();
        const headers = requestHeaders();
        const init = { method, headers, credentials: "include" };
        if (body !== null) {
            headers["Content-Type"] = "application/json";
            init.body = JSON.stringify(body);
        }
        const fail = (message, status = 0) => {
            if (throwOnError) { const error = new Error(message); error.status = status; throw error; }
            if (!quiet) toast(message, "danger");
            return null;
        };
        let response;
        try {
            response = await fetch(`${API_URL}${path}`, init);
        } catch (error) {
            return fail(`Unable to reach the API: ${error.message}`);
        }
        if (response.status === 401 && !retried && (await renewToken())) {
            return api(path, { method, body, quiet, throwOnError, raw, retried: true });
        }
        if (response.status === 401) {
            // Keep portal jwtToken; do not force SocialX login.html when behind gateway
            if (gw && !gw.isLocalHost()) {
                toLogin({ clear: false });
                return null;
            }
            toLogin();
            return null;
        }
        if (!response.ok) {
            let payload = null;
            try { payload = await response.json(); } catch { /* non-JSON error */ }
            return fail(errorMessage(payload, response.status), response.status);
        }
        if (response.status === 204) return true;
        return raw ? response : response.json();
    }

    function renderNav(active) {
        const root = document.getElementById("sidebar");
        if (!root || !state.me) return;
        const { capabilities, user } = state.me;
        const links = NAV.filter(item => item.show(capabilities, state.me)).map(item => {
            const on = item.key === active;
            return `<a class="sx-nav-link${on ? " is-active" : ""}" href="${item.href}"${on ? ' aria-current="page"' : ""} data-nav="${item.key}">
                ${esc(item.label)}${item.badge ? `<span class="sx-nav-count" data-badge="${item.badge}"></span>` : ""}</a>`;
        }).join("");
        const settingsHref = user.role === "admin" ? "admin.html#abuse" : "listening.html";
        const name = [user.first_name, user.last_name].filter(Boolean).join(" ") || user.username;
        root.innerHTML = `
            <div class="sx-brand"><div class="sx-brand-mark">X</div>
                <div><div class="sx-brand-name">SocialX</div><div class="sx-brand-sub">by cXfirst</div></div></div>
            ${links}
            <div class="sx-nav-guard" id="navGuard"><b>Guards on</b><span id="navGuardText">Checking…</span></div>
            <div class="sx-nav-user"><div class="sx-avatar">${esc(initials(name))}</div>
                <div><b>${esc(name)}</b><span>${esc(state.me.role_label)}</span></div></div>
            <button class="sx-nav-signout" type="button" id="signOut">Sign out</button>`;
        document.getElementById("signOut").addEventListener("click", signOut);
        root.dataset.settingsHref = settingsHref;
        refreshSummary();
    }

    async function refreshSummary() {
        const summary = await api("/inbox/summary", { quiet: true });
        if (!summary) return;
        state.summary = summary;
        document.querySelectorAll("[data-badge]").forEach(el => {
            const value = summary[el.dataset.badge];
            el.textContent = value ? String(value) : "";
        });
        const text = document.getElementById("navGuardText");
        if (text) {
            const href = document.getElementById("sidebar").dataset.settingsHref;
            text.innerHTML = `${esc(summary.irrelevant_filtered)} irrelevant hits filtered · ${esc(summary.abusive_hidden_today)} abusive comments hidden today · <a href="${href}">settings</a>`;
        }
        document.dispatchEvent(new CustomEvent("sx:summary", { detail: summary }));
    }

    async function signOut() {
        if (!(await confirmDialog("Sign out of SocialX?", { confirmLabel: "Sign out" }))) return;
        if (gw && !gw.isLocalHost()) {
            await gw.gatewayLogout();
            return;
        }
        const refresh = localStorage.getItem("refreshToken");
        await api("/auth/logout", { method: "POST", body: refresh ? { refresh_token: refresh } : null, quiet: true });
        toLogin();
    }

    function noAccess(message) {
        const target = document.querySelector("[data-sx-content]") || document.querySelector(".sx-main");
        if (target) {
            target.innerHTML = `<div class="sx-page"><div class="sx-card sx-empty"><b>Access restricted</b>${esc(message)}<div style="margin-top:12px"><a class="sx-btn sx-btn-primary" href="inbox.html">Back to inbox</a></div></div></div>`;
        }
    }

    async function boot({ nav, capability, adminOnly = false } = {}) {
        if (gw) {
            if (!gw.requireSessionOrRedirect()) return null;
        } else if (!localStorage.getItem("authToken")) {
            toLogin();
            return null;
        }
        let me = await api("/workspace/me", { quiet: true });
        const hasPortalToken = Boolean(
            (gw && gw.syncAuthToken()) ||
            localStorage.getItem("jwtToken") ||
            localStorage.getItem("internalJWT")
        );
        if (!me && hasPortalToken) me = portalMeFallback();
        if (!me) return null;
        state.me = me;
        localStorage.setItem("user", JSON.stringify(me.user));
        renderNav(nav);
        // Portal/DMS default: allow all pages; skip role/capability gates
        if (!hasPortalToken && !me.user.portal) {
            if (adminOnly && me.user.role !== "admin") { noAccess("This page is available only to administrators."); return null; }
            if (capability && !me.capabilities[capability]) {
                noAccess("Your role doesn't include this capability. An administrator can change it in Admin → Role permissions.");
                return null;
            }
        }
        api("/workspace/heartbeat", { method: "POST", quiet: true });
        setInterval(() => api("/workspace/heartbeat", { method: "POST", quiet: true }), 60000);
        setInterval(refreshSummary, 45000);
        return me;
    }

    function downloadBlob(blob, filename) {
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
    }

    function debounce(fn, wait = 300) {
        let timer;
        return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), wait); };
    }

    window.SX = {
        API_URL, state, api, boot, esc, initials, timeAgo, fmtDateTime, safeUrl, chip, toast, modal,
        confirm: confirmDialog, refreshSummary, downloadBlob, debounce, signOut
    };
})();
