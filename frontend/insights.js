/* SocialX Insights page. */
(async function () {
    const { api, esc, toast, modal } = SX;
    const me = await SX.boot({ nav: "insights", capability: "view_insights" });
    if (!me) return;
    const caps = me.capabilities;
    const $ = id => document.getElementById(id);
    const PERIODS = [["today", "Today"], ["week", "This week"], ["month", "Month"], ["quarter", "Quarter"], ["custom", "Custom"]];
    const st = { period: "week", from: "", to: "" };
    $("eyebrow").textContent = `${me.role_label} · all connected channels`;
    $("scheduleBtn").hidden = !caps.export_reports;
    $("exportBtn").hidden = !caps.export_reports;
    $("shareBtn").hidden = !caps.export_reports;

    function query() {
        const params = new URLSearchParams({ period: st.period });
        if (st.period === "custom") { params.set("date_from", st.from); params.set("date_to", st.to); }
        return params;
    }

    function renderPeriods() {
        $("periods").innerHTML = PERIODS.map(([key, label]) => `<button type="button" data-period="${key}" class="${st.period === key ? "is-active" : ""}">${label}</button>`).join("");
        $("customRange").hidden = st.period !== "custom";
    }
    $("periods").addEventListener("click", event => {
        const button = event.target.closest("[data-period]");
        if (!button) return;
        st.period = button.dataset.period;
        renderPeriods();
        if (st.period !== "custom") load();
        else if (st.from && st.to) load();
    });
    $("applyRange").addEventListener("click", () => {
        st.from = $("dateFrom").value; st.to = $("dateTo").value;
        if (!st.from || !st.to) { toast("Choose both dates.", "warning"); return; }
        load();
    });

    async function load() {
        $("content").innerHTML = `<div class="sx-spinner" role="status"></div>`;
        const data = await api(`/insights?${query()}`);
        if (!data) { $("content").innerHTML = `<div class="sx-card sx-empty">Couldn't load insights.</div>`; return; }
        $("content").innerHTML = SXInsightsView.render(data, { editable: caps.edit_listening });
    }

    $("exportBtn").addEventListener("click", async () => {
        const response = await api(`/insights/export.csv?${query()}`, { raw: true });
        if (response) SX.downloadBlob(await response.blob(), `socialx-insights-${st.period}.csv`);
    });

    $("shareBtn").addEventListener("click", async () => {
        const period = st.period === "custom" ? "week" : st.period;
        const result = await api("/insights/share", { method: "POST", body: { period } });
        if (!result) return;
        const url = new URL("share.html", window.location.href);
        url.searchParams.set("token", result.token);
        modal({
            title: "Share a read-only report",
            body: `<p>Anyone with this link can view the <b>${esc(period)}</b> insights summary without logging in. It contains aggregated numbers only and expires in ${result.expires_in_days} days.</p>
                <input class="sx-input" id="shareUrl" readonly value="${esc(url.href)}" aria-label="Share link">`,
            actions: [{ label: "Close" }, { label: "Copy link", kind: "primary", onClick: async () => {
                try { await navigator.clipboard.writeText(url.href); toast("Link copied.", "success"); }
                catch { document.getElementById("shareUrl").select(); toast("Press Ctrl+C to copy.", "info"); }
                return true;
            } }]
        });
        if (period !== st.period) toast("Custom ranges can't be shared; the weekly summary was shared.", "warning");
    });

    $("scheduleBtn").addEventListener("click", async () => {
        const current = await api("/insights/schedule");
        if (!current) return;
        modal({
            title: "Schedule report",
            body: `<label class="sx-toggle"><span>Send this report on a schedule</span><input type="checkbox" id="schOn" ${current.enabled ? "checked" : ""}></label>
                <label class="sx-label">Frequency<select class="sx-select" id="schFreq">${["daily", "weekly", "monthly"].map(value => `<option value="${value}" ${current.frequency === value ? "selected" : ""}>${value[0].toUpperCase() + value.slice(1)}</option>`).join("")}</select></label>
                <label class="sx-label">Recipient email<input class="sx-input" type="email" id="schEmail" value="${esc(current.email)}" placeholder="team@company.com"></label>
                <div class="sx-alert info">Your preference is saved now. Automatic email delivery needs SMTP configured on the server (SMTP_* settings).</div>`,
            actions: [{ label: "Cancel" }, { label: "Save", kind: "primary", onClick: async ({ dialog }) => {
                const result = await api("/insights/schedule", { method: "PUT", body: {
                    enabled: dialog.querySelector("#schOn").checked, frequency: dialog.querySelector("#schFreq").value, email: dialog.querySelector("#schEmail").value.trim()
                } });
                if (!result) return true;
                toast("Schedule saved.", "success");
            } }]
        });
    });

    renderPeriods();
    await load();
})();
