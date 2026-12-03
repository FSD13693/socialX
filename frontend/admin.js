/* SocialX Admin: users & access, permissions, AI, approval rules, abuse and language. */
(async function () {
    const { api, esc, chip, toast, modal, fmtDateTime, debounce } = SX;
    const me = await SX.boot({ nav: "admin", adminOnly: true });
    if (!me) return;
    const $ = id => document.getElementById(id);
    const ROLE_TONE = { agent: "neu", team_leader: "blue", manager: "pos", admin: "warn" };
    const ROLE_LABEL = { agent: "Agent", team_leader: "Supervisor", manager: "Manager", admin: "Admin" };
    const APPROVAL_LABEL = { rules: "Per rules (money / leadership)", all: "All replies", none: "None" };
    const ABUSE_LABEL = { profanity: "Profanity / slurs in public comments", threat: "Threats or harassment", leadership: "Abuse aimed at leadership", private: "Abusive DM (private)", spam: "Spam / bot replies" };
    const ACTION_LABEL = { hide: "Hide in inbox", hide_escalate: "Hide + escalate to supervisor", hide_alert: "Hide + alert manager", mask: "Mask & route", flag: "Flag only" };
    const st = { users: [], config: null, permissions: null };

    /* ----- users ----- */
    async function loadUsers() {
        const search = $("userSearch").value.trim();
        const data = await api(`/workspace/users${search ? `?search=${encodeURIComponent(search)}` : ""}`);
        if (!data) return;
        st.users = data.data;
        renderUsers();
        renderLangUsers();
    }
    function renderUsers() {
        const role = $("userRoleFilter").value, status = $("userStatusFilter").value;
        const rows = st.users.filter(user => (!role || user.role === role)
            && (!status || (status === "active") === user.is_active));
        $("usersCount").textContent = `Team members · ${rows.length}${rows.length === st.users.length ? "" : ` of ${st.users.length}`}`;
        const count = key => st.users.filter(user => user.role === key).length;
        $("userStats").innerHTML = [["Total", st.users.length], ["Active", st.users.filter(user => user.is_active).length],
            ...Object.entries(ROLE_LABEL).map(([key, label]) => [label + "s", count(key)])]
            .map(([label, value]) => `<div class="sx-stat"><b>${value}</b><span>${esc(label)}</span></div>`).join("");
        $("usersBody").innerHTML = rows.length ? rows.map(user => {
            const self = user.id === me.user.id;
            return `<tr>
            <td><b>${esc(user.name)}${self ? " (you)" : ""}</b><div class="sx-sub">${esc(user.email)}</div></td>
            <td>${chip(ROLE_LABEL[user.role] || user.role, ROLE_TONE[user.role] || "neu", "sx-chip-lg")}</td>
            <td>${chip(user.is_active ? "Active" : "Inactive", user.is_active ? "pos" : "muted")}</td>
            <td>${esc(user.brands.join(", ") || "All brands")}</td><td class="sx-muted">${esc(user.channels.join(", ") || "All")}</td>
            <td>${user.max_open_tickets ?? "—"}</td><td>${esc(APPROVAL_LABEL[user.approval_mode] || user.approval_mode)}</td>
            <td class="sx-muted">${user.last_active ? esc(SX.timeAgo(user.last_active)) : "Never"}</td>
            <td><div class="sx-btn-row">
                <button type="button" class="sx-btn sx-btn-sm" data-user-act="edit" data-id="${esc(user.id)}" aria-label="Edit ${esc(user.name)}">Edit</button>
                <button type="button" class="sx-btn sx-btn-sm" data-user-act="reset" data-id="${esc(user.id)}" aria-label="Reset password for ${esc(user.name)}">Reset password</button>
                ${self ? "" : `<button type="button" class="sx-btn sx-btn-sm" data-user-act="toggle" data-id="${esc(user.id)}">${user.is_active ? "Deactivate" : "Activate"}</button>
                <button type="button" class="sx-btn sx-btn-sm sx-btn-danger" data-user-act="delete" data-id="${esc(user.id)}" aria-label="Delete ${esc(user.name)}">Delete</button>`}
            </div></td></tr>`;
        }).join("") : `<tr><td colspan="9"><div class="sx-empty">No users match your filters.</div></td></tr>`;
    }
    $("userSearch").addEventListener("input", debounce(loadUsers, 300));
    $("userRoleFilter").addEventListener("change", renderUsers);
    $("userStatusFilter").addEventListener("change", renderUsers);
    $("usersBody").addEventListener("click", async event => {
        const button = event.target.closest("[data-user-act]");
        if (!button) return;
        const user = st.users.find(item => item.id === button.dataset.id);
        const act = button.dataset.userAct;
        if (act === "edit") editUser(user);
        else if (act === "reset") resetPassword(user);
        else if (act === "toggle") {
            const next = !user.is_active;
            if (!await SX.confirm(`${next ? "Activate" : "Deactivate"} ${user.name}?${next ? "" : " They will no longer be able to sign in."}`, { confirmLabel: next ? "Activate" : "Deactivate" })) return;
            if (await api(`/users/${user.id}`, { method: "PUT", body: { is_active: next } })) { toast(`${user.name} ${next ? "activated" : "deactivated"}.`, "success"); loadUsers(); }
        } else if (act === "delete") {
            if (!await SX.confirm(`Delete ${user.name} permanently? This can't be undone. If they have activity history, deactivate them instead.`, { confirmLabel: "Delete" })) return;
            if (await api(`/users/${user.id}`, { method: "DELETE" })) { toast(`${user.name} deleted.`, "success"); loadUsers(); }
        }
    });

    function resetPassword(user) {
        modal({
            title: `Reset password for ${user.name}`,
            body: `<label class="sx-label">New temporary password<input class="sx-input" id="rPass" type="password" minlength="10" maxlength="72" autocomplete="new-password"></label>
                <p class="sx-sub">10+ characters with upper and lower case, a number and a symbol. Share it securely.</p>`,
            actions: [{ label: "Cancel" }, { label: "Reset password", kind: "primary", onClick: async ({ dialog }) => {
                if (!await api(`/users/${user.id}/reset-password`, { method: "POST", body: { password: dialog.querySelector("#rPass").value } })) return true;
                toast("Password reset.", "success");
            } }]
        });
    }

    function editUser(user) {
        const self = user.id === me.user.id;
        modal({
            title: `Edit ${user.name}`, wide: true,
            body: `<div class="sx-row" style="gap:12px">
                <label class="sx-label" style="flex:1 1 220px">First name<input class="sx-input" id="uFirst" maxlength="100" value="${esc(user.first_name || "")}"></label>
                <label class="sx-label" style="flex:1 1 220px">Last name<input class="sx-input" id="uLast" maxlength="100" value="${esc(user.last_name || "")}"></label></div>
                <div class="sx-row" style="gap:12px">
                <label class="sx-label" style="flex:1 1 220px">Role<select class="sx-select" id="uRole" ${self ? "disabled" : ""}>${Object.entries(ROLE_LABEL).map(([value, label]) => `<option value="${value}" ${user.role === value ? "selected" : ""}>${label}</option>`).join("")}</select></label>
                <label class="sx-label" style="flex:1 1 220px">Account<select class="sx-select" id="uActive" ${self ? "disabled" : ""}><option value="true" ${user.is_active ? "selected" : ""}>Active</option><option value="false" ${user.is_active ? "" : "selected"}>Inactive</option></select></label></div>
                <label class="sx-label">Brands (comma separated; empty = all)<input class="sx-input" id="uBrands" value="${esc(user.brands.join(", "))}"></label>
                <label class="sx-label">Channels (comma separated; empty = all)<input class="sx-input" id="uChannels" value="${esc(user.channels.join(", "))}" placeholder="Facebook, Instagram"></label>
                <div class="sx-row" style="gap:12px">
                <label class="sx-label" style="flex:1 1 220px">Max open tickets (empty = unlimited)<input class="sx-input" id="uMax" type="number" min="1" max="500" value="${user.max_open_tickets ?? ""}"></label>
                <label class="sx-label" style="flex:1 1 220px">Approval needed<select class="sx-select" id="uApproval">${Object.entries(APPROVAL_LABEL).map(([value, label]) => `<option value="${value}" ${user.approval_mode === value ? "selected" : ""}>${label}</option>`).join("")}</select></label></div>
                ${self ? '<p class="sx-sub">You can\'t change your own role or deactivate your own account.</p>' : ""}`,
            actions: [{ label: "Cancel" }, { label: "Save changes", kind: "primary", onClick: async ({ dialog }) => {
                const list = id => dialog.querySelector(id).value.split(",").map(item => item.trim()).filter(Boolean);
                const max = dialog.querySelector("#uMax").value;
                const account = { first_name: dialog.querySelector("#uFirst").value.trim() || null, last_name: dialog.querySelector("#uLast").value.trim() || null };
                if (!self) { account.role = dialog.querySelector("#uRole").value; account.is_active = dialog.querySelector("#uActive").value === "true"; }
                const profile = { brands: list("#uBrands"), channels: list("#uChannels"), approval_mode: dialog.querySelector("#uApproval").value,
                    ...(max ? { max_open_tickets: Number(max) } : { clear_max_open_tickets: true }) };
                const [a, b] = [await api(`/users/${user.id}`, { method: "PUT", body: account }), await api(`/workspace/users/${user.id}/profile`, { method: "PUT", body: profile })];
                if (!a || !b) return true;
                toast("User updated.", "success");
                loadUsers();
            } }]
        });
    }

    $("addUserBtn").addEventListener("click", () => modal({
        title: "Add a team member",
        body: `<div class="sx-row" style="gap:12px">
            <label class="sx-label" style="flex:1 1 220px">First name<input class="sx-input" id="iFirst" maxlength="100"></label>
            <label class="sx-label" style="flex:1 1 220px">Last name<input class="sx-input" id="iLast" maxlength="100"></label></div>
            <label class="sx-label">Username<input class="sx-input" id="iUser" minlength="3" maxlength="50" placeholder="priya_s"></label>
            <label class="sx-label">Email<input class="sx-input" id="iEmail" type="email" placeholder="priya@company.com"></label>
            <label class="sx-label">Temporary password<input class="sx-input" id="iPass" type="password" minlength="10" maxlength="72" autocomplete="new-password"></label>
            <label class="sx-label">Role<select class="sx-select" id="iRole">${Object.entries(ROLE_LABEL).map(([value, label]) => `<option value="${value}" ${value === "agent" ? "selected" : ""}>${label}</option>`).join("")}</select></label>
            <p class="sx-sub">Use 10+ characters with upper and lower case, a number and a symbol. Share the temporary password securely; there is no email invitation yet.</p>`,
        actions: [{ label: "Cancel" }, { label: "Create account", kind: "primary", onClick: async ({ dialog }) => {
            const val = id => dialog.querySelector(id).value.trim();
            const created = await api("/users", { method: "POST", body: {
                username: val("#iUser"), email: val("#iEmail"), password: dialog.querySelector("#iPass").value, role: val("#iRole"),
                first_name: val("#iFirst") || null, last_name: val("#iLast") || null } });
            if (!created) return true;
            toast(`Account created for ${created.username}.`, "success");
            loadUsers();
        } }]
    }));

    /* ----- permissions ----- */
    async function loadPermissions() {
        const data = await api("/workspace/permissions");
        if (!data) return;
        st.permissions = data;
        $("permTable").innerHTML = `<thead><tr><th>Capability</th>${data.roles.map(role => `<th style="text-align:center">${esc(role.label)}</th>`).join("")}</tr></thead><tbody>
            ${data.capabilities.map(cap => `<tr><td>${esc(cap.label)}</td>${data.roles.map(role => {
                const on = cap.cells[role.key];
                const locked = cap.locked_admin && role.key === "admin";
                return `<td style="text-align:center"><button type="button" class="sx-perm${on ? " on" : ""}" data-cap="${cap.key}" data-role="${role.key}" ${locked ? "disabled" : ""}
                    aria-label="${esc(cap.label)} for ${esc(role.label)}: ${on ? "allowed" : "not allowed"}" aria-pressed="${on}">${on ? "✓" : "—"}</button></td>`;
            }).join("")}</tr>`).join("")}</tbody>`;
    }
    $("permTable").addEventListener("click", async event => {
        const button = event.target.closest("[data-cap]");
        if (!button) return;
        const next = button.getAttribute("aria-pressed") !== "true";
        const result = await api("/workspace/permissions", { method: "PUT", body: { matrix: { [button.dataset.cap]: { [button.dataset.role]: next } } } });
        if (result) { await loadPermissions(); toast("Permission updated.", "success"); }
    });

    /* ----- config sections ----- */
    function fillConfig(config) {
        st.config = config;
        const ai = config.ai_provider;
        $("aiProvider").value = ai.provider;
        $("aiBudget").value = ai.monthly_token_budget;
        $("aiAlert").value = ai.alert_percent;
        $("aiCap").value = ai.reply_token_cap;
        $("aiMask").checked = ai.mask_pii;
        const budgetM = ai.monthly_token_budget >= 1e6 ? `${(ai.monthly_token_budget / 1e6).toFixed(1).replace(".0", "")}M` : ai.monthly_token_budget;
        $("aiUsage").textContent = `${config.ai_tokens_used} / ${budgetM}`;
        $("aiBar").style.width = `${Math.min(100, Math.round(100 * config.ai_tokens_used / ai.monthly_token_budget))}%`;
        const rules = config.approval_rules;
        $("ruleMoney").checked = rules.money; $("ruleLeader").checked = rules.leadership;
        $("ruleNew").checked = rules.new_agent_all; $("ruleDays").value = rules.new_agent_days;
        $("ruleReachOn").checked = rules.reach_enabled; $("ruleReach").value = rules.reach_followers;
        $("slaMinutes").value = config.sla.first_response_minutes;
        const abuse = config.abuse;
        $("abuseRows").innerHTML = config.abuse_categories.map(key => `<tr><td>${esc(ABUSE_LABEL[key])}</td><td>
            <select class="sx-select sx-select-sm" data-abuse="${key}" aria-label="${esc(ABUSE_LABEL[key])} action">${config.abuse_actions.map(action => `<option value="${action}" ${abuse.actions[key] === action ? "selected" : ""}>${ACTION_LABEL[action]}</option>`).join("")}</select></td></tr>`).join("");
        $("abContext").checked = abuse.ai_context_check; $("abNotify").checked = abuse.notify_supervisor;
        $("wordLists").innerHTML = abuse.word_lists.map(list => `<span class="sx-chip blue sx-chip-lg">${esc(list.name)} (${list.count})
            <button type="button" class="sx-link-btn" style="text-decoration:none;margin-left:4px" data-del-list="${esc(list.name)}" aria-label="Delete list ${esc(list.name)}">×</button></span>`).join("") +
            `<button type="button" class="sx-btn sx-btn-sm sx-btn-dashed" id="uploadList" style="border-radius:12px">+ Upload list</button>`;
        const language = config.language;
        $("lgDetect").checked = language.auto_detect; $("lgTranslate").checked = language.translate_incoming;
        $("lgDefault").value = language.default_reply; $("lgPreview").checked = language.preview_translation;
        $("langChips").innerHTML = config.languages.map(name => `<button type="button" class="sx-pill${language.enabled.includes(name) ? " is-active" : ""}" data-lang="${name}" aria-pressed="${language.enabled.includes(name)}">${name}</button>`).join("");
        renderLangUsers();
    }
    function renderLangUsers() {
        $("langUsers").innerHTML = st.users.slice(0, 8).map(user => `<tr><td>${esc(user.name)}</td><td>${esc(!user.language_preference || user.language_preference === "en" ? "English" : user.language_preference)}</td></tr>`).join("") || `<tr><td colspan="2" class="sx-muted">No users yet.</td></tr>`;
    }
    async function loadConfig() {
        const config = await api("/workspace/config");
        if (config) fillConfig(config);
    }
    const saveSection = async (section, body, message) => {
        const result = await api(`/workspace/config/${section}`, { method: "PUT", body });
        if (result) { fillConfig(result); toast(message, "success"); }
    };
    $("aiSave").addEventListener("click", () => saveSection("ai_provider", {
        provider: $("aiProvider").value, monthly_token_budget: Number($("aiBudget").value), alert_percent: Number($("aiAlert").value),
        reply_token_cap: Number($("aiCap").value), mask_pii: $("aiMask").checked }, "AI settings saved."));
    $("ruleSave").addEventListener("click", async () => {
        await saveSection("approval_rules", { money: $("ruleMoney").checked, leadership: $("ruleLeader").checked, new_agent_all: $("ruleNew").checked,
            new_agent_days: Number($("ruleDays").value), reach_enabled: $("ruleReachOn").checked, reach_followers: Number($("ruleReach").value) }, "Approval rules saved.");
        await saveSection("sla", { first_response_minutes: Number($("slaMinutes").value) }, "SLA target saved.");
    });
    $("abuseSave").addEventListener("click", () => {
        const actions = {};
        document.querySelectorAll("[data-abuse]").forEach(select => { actions[select.dataset.abuse] = select.value; });
        saveSection("abuse", { actions, ai_context_check: $("abContext").checked, notify_supervisor: $("abNotify").checked }, "Abuse settings saved.");
    });
    $("langSave").addEventListener("click", () => {
        const enabled = [...document.querySelectorAll("[data-lang]")].filter(button => button.getAttribute("aria-pressed") === "true").map(button => button.dataset.lang);
        saveSection("language", { auto_detect: $("lgDetect").checked, translate_incoming: $("lgTranslate").checked, default_reply: $("lgDefault").value,
            preview_translation: $("lgPreview").checked, enabled }, "Language settings saved.");
    });
    $("langChips").addEventListener("click", event => {
        const button = event.target.closest("[data-lang]");
        if (!button) return;
        const on = button.getAttribute("aria-pressed") !== "true";
        button.setAttribute("aria-pressed", String(on));
        button.classList.toggle("is-active", on);
    });

    $("wordLists").addEventListener("click", async event => {
        if (event.target.closest("#uploadList")) { $("listFile").click(); return; }
        const del = event.target.closest("[data-del-list]");
        if (del && await SX.confirm(`Delete the “${del.dataset.delList}” word list?`, { confirmLabel: "Delete" })) {
            if (await api(`/workspace/abuse/word-lists/${encodeURIComponent(del.dataset.delList)}`, { method: "DELETE" })) { toast("Word list deleted.", "success"); loadConfig(); }
        }
    });
    $("listFile").addEventListener("change", async event => {
        const file = event.target.files[0];
        event.target.value = "";
        if (!file) return;
        const words = (await file.text()).split(/[\n,;]/).map(item => item.trim()).filter(Boolean);
        if (!words.length) { toast("The file has no terms.", "warning"); return; }
        if (await api("/workspace/abuse/word-lists", { method: "POST", body: { name: file.name.replace(/\.[^.]+$/, "").slice(0, 60), words } })) {
            toast(`Uploaded ${words.length} terms.`, "success"); loadConfig();
        }
    });

    /* ----- integrations ----- */
    st.platforms = [];
    st.accounts = [];
    async function loadAccounts() {
        const [platforms, accounts] = await Promise.all([api("/platforms"), api("/platform-credentials")]);
        if (!platforms || !accounts) return;
        st.platforms = platforms.data;
        st.accounts = accounts.data;
        $("accountsCount").textContent = `Connected accounts · ${st.accounts.length}`;
        $("accountsBody").innerHTML = st.accounts.length ? st.accounts.map(acc => `<tr>
            <td><b>${esc(acc.platform)}</b></td>
            <td>${esc(acc.business_account_name || acc.business_account_id)}<div class="sx-sub">${esc(acc.business_account_id)}</div></td>
            <td>${chip(acc.is_active ? "Active" : "Paused", acc.is_active ? "pos" : "muted")} <span class="sx-sub">${esc(acc.sync_status || "")}</span></td>
            <td class="sx-muted">${esc(acc.scope || "—")}</td>
            <td class="sx-muted">${acc.last_sync_at ? esc(SX.timeAgo(acc.last_sync_at)) : "Never"}</td>
            <td><div class="sx-btn-row">
                <button type="button" class="sx-btn sx-btn-sm" data-acc-act="verify" data-id="${esc(acc.id)}">Verify access</button>
                <button type="button" class="sx-btn sx-btn-sm" data-acc-act="edit" data-id="${esc(acc.id)}">Edit</button>
                <button type="button" class="sx-btn sx-btn-sm" data-acc-act="toggle" data-id="${esc(acc.id)}">${acc.is_active ? "Pause" : "Resume"}</button>
                <button type="button" class="sx-btn sx-btn-sm sx-btn-danger" data-acc-act="delete" data-id="${esc(acc.id)}">Disconnect</button>
            </div></td></tr>`).join("")
            : `<tr><td colspan="6"><div class="sx-empty"><b>No accounts connected</b>Connect a social account to start receiving conversations.</div></td></tr>`;
    }
    $("accountsBody").addEventListener("click", async event => {
        const button = event.target.closest("[data-acc-act]");
        if (!button) return;
        const acc = st.accounts.find(item => item.id === button.dataset.id);
        const act = button.dataset.accAct;
        if (act === "verify") {
            const result = await api(`/monitoring/accounts/${acc.id}/verify`, { method: "POST" });
            if (result) { toast(result.scope ? `Access verified. Scopes: ${result.scope}` : "Access verified.", "success"); loadAccounts(); }
        } else if (act === "toggle") {
            if (await api(`/platform-credentials/${acc.id}`, { method: "PUT", body: { is_active: !acc.is_active } })) { toast(acc.is_active ? "Account paused." : "Account resumed.", "success"); loadAccounts(); }
        } else if (act === "delete") {
            if (!await SX.confirm(`Disconnect ${acc.business_account_name || acc.business_account_id} (${acc.platform})? Syncing stops and the stored token is removed.`, { confirmLabel: "Disconnect" })) return;
            if (await api(`/platform-credentials/${acc.id}`, { method: "DELETE" })) { toast("Account disconnected.", "success"); loadAccounts(); }
        } else if (act === "edit") {
            modal({
                title: `Edit ${acc.platform} account`,
                body: `<label class="sx-label">Display name<input class="sx-input" id="aName" maxlength="255" value="${esc(acc.business_account_name || "")}"></label>
                    <label class="sx-label">Scopes<input class="sx-input" id="aScope" maxlength="1000" value="${esc(acc.scope || "")}"></label>
                    <label class="sx-label">Replace access token (leave empty to keep)<input class="sx-input" id="aToken" type="password" autocomplete="off"></label>`,
                actions: [{ label: "Cancel" }, { label: "Save", kind: "primary", onClick: async ({ dialog }) => {
                    const body = { business_account_name: dialog.querySelector("#aName").value.trim() || null, scope: dialog.querySelector("#aScope").value.trim() || null };
                    const token = dialog.querySelector("#aToken").value;
                    if (token) body.access_token = token;
                    if (!await api(`/platform-credentials/${acc.id}`, { method: "PUT", body })) return true;
                    toast("Account updated.", "success");
                    loadAccounts();
                } }]
            });
        }
    });
    $("connectBtn").addEventListener("click", () => {
        const options = st.platforms.filter(platform => platform.is_active);
        if (!options.length) { toast("No platforms are enabled for integrations.", "warning"); return; }
        modal({
            title: "Connect a social account",
            body: `<label class="sx-label">Platform<select class="sx-select" id="cPlatform">${options.map(platform => `<option value="${esc(platform.id)}">${esc(platform.display_name)}</option>`).join("")}</select></label>
                <label class="sx-label">Business account ID<input class="sx-input" id="cId" maxlength="255"></label>
                <label class="sx-label">Account name<input class="sx-input" id="cName" maxlength="255"></label>
                <label class="sx-label">Access token<input class="sx-input" id="cToken" type="password" maxlength="2000" autocomplete="off"></label>
                <label class="sx-label">Scopes (optional)<input class="sx-input" id="cScope" maxlength="1000" placeholder="pages_read_engagement, pages_messaging"></label>`,
            actions: [{ label: "Cancel" }, { label: "Connect", kind: "primary", onClick: async ({ dialog }) => {
                const val = id => dialog.querySelector(id).value.trim();
                const created = await api("/platform-credentials", { method: "POST", body: {
                    platform_id: val("#cPlatform"), business_account_id: val("#cId"), business_account_name: val("#cName") || null,
                    access_token: dialog.querySelector("#cToken").value, scope: val("#cScope") || null } });
                if (!created) return true;
                toast("Account connected.", "success");
                loadAccounts();
            } }]
        });
    });

    /* ----- ticket automation ----- */
    async function loadTicketSettings() {
        const result = await api("/settings");
        if (!result) return;
        const data = result.data;
        $("syncInterval").value = data.platform_sync_interval_minutes;
        $("autoCreate").checked = data.auto_create_tickets;
        $("autoAssign").checked = data.ticket_auto_assign;
        $("requireApproval").checked = data.require_response_approval;
    }
    $("ticketSave").addEventListener("click", async () => {
        const result = await api("/settings", { method: "PUT", body: {
            platform_sync_interval_minutes: Number($("syncInterval").value), auto_create_tickets: $("autoCreate").checked,
            ticket_auto_assign: $("autoAssign").checked, require_response_approval: $("requireApproval").checked } });
        if (result) toast("Ticket settings saved.", "success");
    });

    /* ----- audit log ----- */
    const AUDIT_PAGE = 50;
    let auditOffset = 0;
    async function loadAudit(reset) {
        if (reset) auditOffset = 0;
        const action = $("auditFilter").value;
        const data = await api(`/workspace/audit-logs?limit=${AUDIT_PAGE}&offset=${auditOffset}${action ? `&action=${encodeURIComponent(action)}` : ""}`);
        if (!data) return;
        const rows = data.data.map(item => `<tr><td class="sx-muted">${esc(fmtDateTime(item.created_at))}</td><td>${esc(item.user)}</td><td><b>${esc(item.action)}</b></td><td class="sx-muted">${esc(item.entity_type || "")}</td></tr>`).join("");
        $("auditBody").innerHTML = reset ? rows : $("auditBody").innerHTML + rows;
        if (reset && !rows) $("auditBody").innerHTML = '<tr><td colspan="4"><div class="sx-empty">No events yet.</div></td></tr>';
        auditOffset += data.data.length;
        $("auditCount").textContent = `Audit log · ${data.total} events`;
        $("auditMore").hidden = auditOffset >= data.total;
    }
    $("auditFilter").addEventListener("change", () => loadAudit(true));
    $("auditMore").addEventListener("click", () => loadAudit(false));

    /* ----- tabs ----- */
    const TABS = ["team", "permissions", "integrations", "settings", "audit"];
    const ANCHOR_TAB = { permissions: "permissions", tickets: "settings", ai: "settings", approval: "settings", abuse: "settings", language: "settings" };
    const loaded = new Set();
    function showTab(name, scrollTo) {
        if (!TABS.includes(name)) name = "team";
        document.querySelectorAll(".sx-tab").forEach(tab => {
            const on = tab.dataset.tab === name;
            tab.classList.toggle("is-active", on);
            tab.setAttribute("aria-selected", String(on));
        });
        TABS.forEach(key => { $(`panel-${key}`).hidden = key !== name; });
        if (!loaded.has(name)) {
            loaded.add(name);
            if (name === "integrations") loadAccounts();
            if (name === "audit") loadAudit(true);
            if (name === "settings") loadTicketSettings();
        }
        if (scrollTo) document.getElementById(scrollTo)?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    function route() {
        const hash = location.hash.replace("#", "");
        if (TABS.includes(hash)) showTab(hash);
        else if (ANCHOR_TAB[hash]) showTab(ANCHOR_TAB[hash], hash);
        else showTab("team");
    }
    document.querySelector(".sx-tabs").addEventListener("click", event => {
        const tab = event.target.closest("[data-tab]");
        if (tab) location.hash = tab.dataset.tab;
    });
    window.addEventListener("hashchange", route);

    await Promise.all([loadUsers(), loadPermissions(), loadConfig()]);
    route();
})();
