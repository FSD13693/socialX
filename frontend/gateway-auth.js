/* Gateway / portal session helpers — same pattern as video-assist. */
(function () {
    const TOKEN_KEYS = [
        "jwtToken", "internalJWT", "internaljwt",
        "authToken", "access_token", "accessToken",
        "id_token", "idToken", "jwt", "token"
    ];

    function isLocalHost() {
        const host = location.hostname;
        return host === "localhost" || host === "127.0.0.1" || host === "0.0.0.0";
    }

    function readCookie(name) {
        try {
            const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
            return match ? decodeURIComponent(match[1]) : "";
        } catch {
            return "";
        }
    }

    function portalToken(value) {
        if (value == null) return "";
        let raw = String(value).trim();
        if (!raw) return "";
        // Stored as JSON string / quoted value
        if ((raw.startsWith('"') && raw.endsWith('"')) || (raw.startsWith("'") && raw.endsWith("'"))) {
            raw = raw.slice(1, -1).trim();
        }
        if (raw.startsWith("{") && raw.includes("token")) {
            try {
                const parsed = JSON.parse(raw);
                raw = String(
                    parsed.jwtToken || parsed.internalJWT || parsed.access_token ||
                    parsed.accessToken || parsed.token || parsed.jwt || ""
                ).trim();
            } catch { /* keep raw */ }
        }
        const token = raw.replace(/^Bearer\s+/i, "").trim();
        // Accept any non-empty portal token (JWT or opaque gateway token)
        return token.length >= 8 ? token : "";
    }

    function gatewayTokenFromStorage() {
        for (const store of [localStorage, sessionStorage]) {
            for (const key of TOKEN_KEYS) {
                let value = "";
                try { value = store.getItem(key) || ""; } catch { value = ""; }
                const token = portalToken(value);
                if (token) return token;
            }
        }
        for (const key of TOKEN_KEYS) {
            const token = portalToken(readCookie(key));
            if (token) return token;
        }
        const params = new URLSearchParams(location.search);
        return portalToken(
            params.get("token") ||
            params.get("access_token") ||
            params.get("jwtToken") ||
            params.get("internalJWT") ||
            ""
        );
    }

    function hasAnyStoredToken() {
        for (const store of [localStorage, sessionStorage]) {
            for (const key of TOKEN_KEYS) {
                try {
                    if (portalToken(store.getItem(key) || "")) return true;
                } catch { /* ignore */ }
            }
        }
        return Boolean(gatewayTokenFromStorage());
    }

    function syncAuthToken() {
        const token = gatewayTokenFromStorage();
        if (token) {
            try { localStorage.setItem("authToken", token); } catch { /* ignore */ }
            try { localStorage.setItem("jwtToken", token); } catch { /* ignore */ }
            try { localStorage.setItem("internalJWT", token); } catch { /* ignore */ }
        }
        return token;
    }

    function isGatewaySession() {
        return !isLocalHost() || hasAnyStoredToken();
    }

    function userFromPortalToken(token) {
        if (!token) return null;
        try {
            const parts = token.split(".");
            if (parts.length < 2) return null;
            const body = parts[1].replace(/-/g, "+").replace(/_/g, "/");
            const padded = body + "=".repeat((4 - (body.length % 4)) % 4);
            const payload = JSON.parse(atob(padded));
            const email = String(payload.emailID || payload.email || payload.preferred_username || "").trim();
            const id = String(payload.employeeId || payload.sub || payload.jti || email || "portal-user").trim();
            const name = String(payload.name || payload.preferred_username || email || id).trim();
            const partsName = name.split(/\s+/).filter(Boolean);
            return {
                id,
                username: email || id,
                email: email || `${id}@portal.local`,
                role: "admin",
                first_name: partsName[0] || name,
                last_name: partsName.slice(1).join(" ") || "",
                portal: true
            };
        } catch {
            return {
                id: "portal-user",
                username: "portal-user",
                email: "portal@cxfirst.ai",
                role: "admin",
                first_name: "Portal",
                last_name: "User",
                portal: true
            };
        }
    }

    /** Portal/gateway expects raw JWT — a Bearer prefix can break session forwarding. */
    function portalHeaders(extra = {}) {
        const token = syncAuthToken();
        const headers = { Accept: "application/json", ...extra };
        if (!token) return headers;
        headers.Authorization = token;
        headers.internalJWT = token;
        return headers;
    }

    function authHeaders(extra = {}) {
        const token = syncAuthToken();
        if (token && (!isLocalHost() || hasAnyStoredToken())) {
            return portalHeaders(extra);
        }
        const headers = { Accept: "application/json", ...extra };
        if (token) headers.Authorization = `Bearer ${token}`;
        return headers;
    }

    function clearPortalTokens() {
        for (const store of [localStorage, sessionStorage]) {
            for (const key of TOKEN_KEYS) {
                try { store.removeItem(key); } catch { /* ignore */ }
            }
        }
        try {
            localStorage.removeItem("refreshToken");
            localStorage.removeItem("user");
        } catch { /* ignore */ }
    }

    function goToGatewayLogin() {
        location.assign(`${location.origin}/login`);
    }

    function goToAppHome() {
        location.replace("inbox.html");
    }

    function requireSessionOrRedirect() {
        const token = syncAuthToken();
        if (token) return token;
        if (isLocalHost()) {
            if (!location.pathname.endsWith("login.html")) location.replace("login.html");
            return "";
        }
        goToGatewayLogin();
        return "";
    }

    async function gatewayLogout() {
        clearPortalTokens();
        if (isLocalHost()) {
            location.href = "login.html";
            return;
        }
        try {
            await fetch(`${location.origin}/logout`, {
                method: "GET",
                credentials: "include",
                redirect: "manual"
            });
        } catch { /* ignore */ }
        goToGatewayLogin();
    }

    window.SXGateway = {
        isLocalHost,
        portalToken,
        gatewayTokenFromStorage,
        hasAnyStoredToken,
        syncAuthToken,
        isGatewaySession,
        userFromPortalToken,
        portalHeaders,
        authHeaders,
        clearPortalTokens,
        goToGatewayLogin,
        goToAppHome,
        requireSessionOrRedirect,
        gatewayLogout
    };
})();
