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

    function portalToken(value) {
        if (!value) return "";
        const token = String(value).replace(/^Bearer\s+/i, "").trim();
        if (!token || token.split(".").length < 2) return "";
        return token;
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
        const params = new URLSearchParams(location.search);
        return portalToken(params.get("token") || params.get("access_token") || params.get("jwtToken") || "");
    }

    function syncAuthToken() {
        const token = gatewayTokenFromStorage();
        if (token) {
            try { localStorage.setItem("authToken", token); } catch { /* ignore */ }
            try { localStorage.setItem("jwtToken", token); } catch { /* ignore */ }
        }
        return token;
    }

    function isGatewaySession() {
        return !isLocalHost() || Boolean(
            localStorage.getItem("jwtToken") ||
            localStorage.getItem("internalJWT") ||
            sessionStorage.getItem("jwtToken")
        );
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
        if (isGatewaySession() && !isLocalHost()) {
            return portalHeaders(extra);
        }
        const token = localStorage.getItem("authToken");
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

    function requireSessionOrRedirect() {
        const token = syncAuthToken();
        if (token) return token;
        if (isLocalHost()) {
            location.replace("login.html");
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
        syncAuthToken,
        isGatewaySession,
        portalHeaders,
        authHeaders,
        clearPortalTokens,
        goToGatewayLogin,
        requireSessionOrRedirect,
        gatewayLogout
    };
})();
