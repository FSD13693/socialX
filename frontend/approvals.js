/* SocialX Approvals & team live view. */
(async function () {
    const { api, esc, chip, toast, modal, timeAgo, fmtDateTime, debounce } = SX;
    const me = await SX.boot({ nav: "approvals", capability: "approve" });
    if (!me) return;
    const $ = id => document.getElementById(id);
    const name = [me.user.first_name, me.user.last_name].filter(Boolean).join(" ") || me.user.username;
    $("eyebrow").textContent = `${me.role_label} · ${name}`;

    const st = { items: [], selected: null, detail: null, text: "", guard: null, busy: false };

    /* ----- KPIs ----- */
    async function loadSummary() {
        const s = await api("/approvals/summary");
        if (!s) return;
        const median = s.median_first_response_minutes;
        let deltaText = "no prior week to compare", deltaTone = "";
        if (s.median_delta_minutes != null) {
            const value = s.median_delta_minutes;
            deltaText = `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value)}m vs last week`;
            deltaTone = value <= 0 ? "good" : "bad";
        }
        const card = (label, value, sub, tone = "") => `<div class="sx-kpi"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div><div class="delta ${tone}">${esc(sub)}</div></div>`;
        $("kpis").innerHTML =
            card("Awaiting approval", s.awaiting, `${s.older_than_15} older than 15 min`, s.older_than_15 ? "bad" : "") +
            card("Median first response", median == null ? "—" : `${Math.round(median)}m`, deltaText, deltaTone) +
            card("SLA breaches today", s.sla_breaches, s.sla_top_channel ? `${s.sla_top_channel_count} on ${s.sla_top_channel}` : "None breached", s.sla_breaches ? "bad" : "good") +
            card("Abuse blocked today", s.abuse_blocked, `${s.abuse_incoming_hidden} incoming hidden · ${s.abuse_drafts_stopped} drafts stopped`) +
            card("Draft template use", s.template_use_percent == null ? "—" : `${s.template_use_percent}%`, s.template_edited_percent == null ? "no template replies yet" : `edited before send: ${s.template_edited_percent}%`);
    }

    /* ----- pending list ----- */
    async function loadPending() {
        const data = await api("/approvals");
        if (!data) return;
        st.items = data.data;
        if (!st.items.some(item => item.id === st.selected)) st.selected = st.items[0]?.id || null;
        renderPending();
        if (st.selected) { if (!st.detail || st.detail.id !== st.selected) await openApproval(st.selected); }
        else renderReview();
    }

    function renderPending() {
        $("pendingList").innerHTML = st.items.length ? st.items.map(item => `
            <button type="button" data-approval="${esc(item.id)}" class="sx-queue-row${item.id === st.selected ? " is-active" : ""}" style="${item.id === st.selected ? "" : ""}">
                <div class="sx-between" style="font-size:12px;color:#5B6478"><span>${esc(item.agent)} · ${esc(item.channel)}</span><span style="color:${item.overdue ? "#9A3412" : "#5B6478"};font-weight:600">${esc(item.age)}</span></div>
                <div style="font-weight:600;margin:4px 0">${esc(item.customer)}</div>
                <div style="font-size:12.5px;color:#374151;line-height:1.4">${esc(item.reason)}${item.required_role === "manager" ? " " + chip("Manager", "warn") : ""}</div>
            </button>`).join("") : `<div class="sx-empty"><b>All clear</b>No replies are waiting for approval.</div>`;
    }
    $("pendingList").addEventListener("click", event => {
        const row = event.target.closest("[data-approval]");
        if (row) { st.selected = row.dataset.approval; renderPending(); openApproval(st.selected); }
    });

    /* ----- review panel ----- */
    function renderReview() {
        const root = $("review");
        const d = st.detail;
        if (!d) {
            root.innerHTML = `<div class="sx-empty" style="margin:auto"><b>Nothing to review</b>When an agent sends a reply for approval, it appears here with the customer's context.</div>`;
            return;
        }
        const ctx = d.context;
        const g = st.guard || d.guard;
        const blocked = g.blocked;
        const chips = [
            blocked ? chip("✕ Abuse guard: blocked", "neg", "sx-chip-lg") : chip("✓ Abuse guard: clean", "pos", "sx-chip-lg"),
            g.pii.length ? chip(`PII: ${g.pii.join(", ")}`, "amber", "sx-chip-lg") : chip("No PII", "pos", "sx-chip-lg"),
            chip(d.send_note, "blue", "sx-chip-lg"),
            ...g.approval.reasons.map(reason => chip(`${reason} → needs approval`, "amber", "sx-chip-lg"))
        ].join("");
        root.innerHTML = `
            <div class="sx-between" style="align-items:flex-start">
                <div><div class="sx-eyebrow">${esc(d.channel)} · drafted by ${esc(d.agent)} · ${esc(d.age)} waiting</div><h2 style="margin:4px 0 0;font-size:18px">${esc(d.customer)}</h2></div>
                ${chip(d.reason, "neg", "sx-chip-lg")}
            </div>
            <div class="sx-row" style="gap:12px">
                <div class="sx-note" style="flex:1 1 280px;font-size:13px"><div class="sx-sub" style="margin-bottom:4px">Customer said · ${esc(d.language_note)}</div>${esc(d.customer_said || "—")}</div>
                <div class="sx-mini-card" style="flex:1 1 280px">
                    <div class="sx-sub" style="font-weight:600;margin-bottom:6px">CUSTOMER CONTEXT · all channels</div>
                    <div><b>Commitments:</b> <span style="color:${ctx.has_open_commitments ? "#9A3412" : "#166534"}">${esc(ctx.commitments)}</span></div>
                    <div><b>Tickets:</b> ${esc(ctx.tickets)}</div>
                    <div><b>Last contact:</b> ${esc(ctx.last_contact)}</div>
                    <div><b>Purchase:</b> ${esc(ctx.purchase)}</div>
                    ${d.interaction_id ? `<a href="inbox.html#interaction=${esc(d.interaction_id)}" style="font-size:12px">Open full timeline →</a>` : ""}
                </div>
            </div>
            <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px">
                <div class="sx-mini-card"><div class="sx-sub" style="margin-bottom:6px">Agent draft</div><div style="font-size:13px;line-height:1.55;white-space:pre-wrap">${esc(d.agent_draft)}</div></div>
                <div class="sx-mini-card" style="border-color:#8FB0DC;background:#F5F9FF"><label for="ed" class="sx-label" style="color:#0B5BC5;font-weight:600">Your edit (tracked)</label>
                    <textarea id="ed" class="sx-textarea" style="margin-top:6px;min-height:96px;${blocked ? "border-color:#C2410C" : ""}"></textarea></div>
            </div>
            ${blocked ? `<div class="sx-alert bad" role="alert"><b>Blocked by abuse guard:</b> “${esc(g.hit)}” can't be posted. Supervisors and admins can't override this. Attempt logged.</div>` : ""}
            <div class="sx-wrap">${chips}<span class="sx-sub" id="edCount"></span></div>
            <label class="sx-label">Coaching note to agent (private)<input class="sx-input" id="coach" maxlength="2000" placeholder="e.g. Don't promise dates before logistics confirms"></label>
            <div class="sx-wrap" style="justify-content:flex-end">
                <button type="button" class="sx-btn sx-btn-lg" data-review="send-back">Send back</button>
                <button type="button" class="sx-btn sx-btn-lg" data-review="take-over">Take over thread</button>
                <button type="button" class="sx-btn sx-btn-lg sx-btn-primary" id="approveBtn" data-review="approve" ${blocked || st.busy || !st.text.trim() ? "disabled" : ""}>Approve &amp; post</button>
            </div>`;
        const ed = $("ed");
        ed.value = st.text;
        $("edCount").textContent = `${st.text.length}${g.max_length ? `/${g.max_length}` : ""} characters`;
        ed.addEventListener("input", () => { st.text = ed.value; $("edCount").textContent = `${st.text.length}${g.max_length ? `/${g.max_length}` : ""} characters`; $("approveBtn").disabled = !st.text.trim(); recheck(); });
    }

    const recheck = debounce(async () => {
        if (!st.detail) return;
        const text = st.text;
        const result = await api("/inbox/guard/check", { method: "POST", body: { content: text, interaction_id: st.detail.interaction_id }, quiet: true });
        if (result && text === st.text) {
            const wasBlocked = st.guard?.blocked ?? st.detail.guard.blocked;
            st.guard = result;
            if (wasBlocked !== result.blocked || result.approval) {
                const cursor = document.activeElement?.id === "ed";
                const coach = $("coach")?.value;
                renderReview();
                if (coach) $("coach").value = coach;
                if (cursor) { const ed = $("ed"); ed.focus(); ed.setSelectionRange(ed.value.length, ed.value.length); }
            }
        }
    }, 300);

    async function openApproval(id) {
        $("review").innerHTML = `<div class="sx-spinner"></div>`;
        const detail = await api(`/approvals/${id}`);
        if (!detail || st.selected !== id) return;
        st.detail = detail;
        st.text = detail.edited_content || detail.agent_draft;
        st.guard = null;
        renderReview();
    }

    $("review").addEventListener("click", async event => {
        const action = event.target.closest("[data-review]")?.dataset.review;
        if (!action || !st.detail || st.busy) return;
        const id = st.detail.id;
        st.busy = true;
        try {
            if (action === "approve") {
                const edited = st.text.trim() !== st.detail.agent_draft.trim() ? st.text.trim() : null;
                const result = await api(`/approvals/${id}/approve`, { method: "POST", body: { edited_content: edited }, throwOnError: true });
                toast(result?.status === "published" ? "Approved and posted." : "Approved.", "success");
            } else if (action === "send-back") {
                await api(`/approvals/${id}/send-back`, { method: "POST", body: { coaching_note: $("coach").value }, throwOnError: true });
                toast("Sent back to the agent with your note.", "success");
            } else if (action === "take-over") {
                const result = await api(`/approvals/${id}/take-over`, { method: "POST", body: {}, throwOnError: true });
                toast("You now own this thread.", "success");
                window.location.href = `inbox.html#interaction=${result.interaction_id}`;
                return;
            }
            st.detail = null;
            await refreshAll();
        } catch (error) {
            toast(error.message, "danger");
            await refreshAll();
        } finally {
            st.busy = false;
        }
    });

    /* ----- team live view ----- */
    const STATUS_TONE = { Available: "pos", Away: "warn", Offline: "neu" };
    const RISK_COLOR = { High: "#9A3412", Medium: "#B45309", Low: "#166534" };
    async function loadTeam() {
        const data = await api("/approvals/team");
        if (!data) return;
        $("teamBody").innerHTML = data.data.length ? data.data.map(member => `
            <tr class="is-click" data-member="${esc(member.id)}" tabindex="0">
                <td><b>${esc(member.name)}</b><div class="sx-sub">${esc(member.role_label)}</div></td>
                <td>${chip(member.status, STATUS_TONE[member.status] || "neu")}</td>
                <td>${member.open}</td><td>${member.handled_today}</td>
                <td>${member.median_frt_minutes == null ? "—" : `${Math.round(member.median_frt_minutes)}m`}</td>
                <td style="color:${RISK_COLOR[member.sla_risk]};font-weight:600">${esc(member.sla_risk)}${member.sla_risk_count ? ` (${member.sla_risk_count})` : ""}</td>
                <td>${member.sentiment_shift == null ? "—" : (member.sentiment_shift > 0 ? "+" : "") + member.sentiment_shift}</td>
                <td class="sx-muted">${esc(member.working_on)}</td></tr>`).join("")
            : `<tr><td colspan="8"><div class="sx-empty">No active agents yet. Invite team members from Admin.</div></td></tr>`;
    }
    $("teamBody").addEventListener("click", event => {
        const row = event.target.closest("[data-member]");
        if (row) openMember(row.dataset.member);
    });
    $("teamBody").addEventListener("keydown", event => {
        if (event.key === "Enter") event.target.closest("[data-member]")?.click();
    });

    async function openMember(id) {
        const data = await api(`/approvals/team/${id}`);
        if (!data) return;
        modal({
            title: `${data.name} — open work (read-only)`, wide: true,
            body: `<div><h3 style="font-size:14px;margin-bottom:8px">Open tickets (${data.open_tickets.length})</h3>
                ${data.open_tickets.length ? `<table class="sx-table"><thead><tr><th>Ticket</th><th>Customer</th><th>Channel</th><th>Subject</th><th>Priority</th><th>Opened</th></tr></thead><tbody>
                ${data.open_tickets.map(item => `<tr><td>${esc(item.number)}</td><td>${esc(item.customer)}</td><td>${esc(item.channel)}</td><td>${esc(item.subject || "")}</td><td>${esc(item.priority)}</td><td>${esc(timeAgo(item.opened_at))}</td></tr>`).join("")}</tbody></table>` : `<div class="sx-empty">No open tickets.</div>`}</div>
                <div><h3 style="font-size:14px;margin-bottom:8px">Recent replies</h3>
                ${data.recent_replies.length ? data.recent_replies.map(item => `<div class="sx-mini-card" style="margin-bottom:8px"><div class="sx-sub">${esc(item.channel)} · ${esc(fmtDateTime(item.sent_at))}</div>${esc(item.content)}</div>`).join("") : `<div class="sx-empty">No published replies yet.</div>`}</div>`,
            actions: [{ label: "Close" }]
        });
    }

    /* ----- rules & reassignment ----- */
    $("rulesBtn").addEventListener("click", async () => {
        const rules = await api("/workspace/approval-rules");
        if (!rules) return;
        const items = [
            [rules.money, "Reply mentions money, refund or voucher → Supervisor"],
            [rules.leadership, "Reply on a leadership post → Supervisor"],
            [rules.new_agent_all, `Agent in first ${rules.new_agent_days} days → all replies`],
            [rules.reach_enabled, `Author has ${Math.round(rules.reach_followers / 1000)}k+ followers → Manager`]
        ];
        modal({
            title: "Approval rules",
            body: `<div class="sx-stack" style="gap:8px">${items.map(([on, text]) => `<div class="sx-rule" style="${on ? "" : "opacity:.55"}">${on ? "✓" : "—"} ${esc(text)}${on ? "" : " (off)"}</div>`).join("")}</div>
                <p class="sx-sub">Per-user overrides and the workspace-wide “require approval for agents” setting also apply. ${me.user.role === "admin" ? '<a href="admin.html#approval">Edit rules in Admin</a>' : "Only administrators can edit rules."}</p>`,
            actions: [{ label: "Close" }]
        });
    });

    $("reassignBtn").addEventListener("click", async () => {
        const team = await api("/approvals/team");
        if (!team) return;
        const options = team.data.map(item => `<option value="${esc(item.id)}">${esc(item.name)} — ${item.open} open</option>`).join("");
        modal({
            title: "Reassign open tickets",
            body: `<label class="sx-label">From<select class="sx-select" id="rFrom">${options}</select></label>
                <label class="sx-label">To<select class="sx-select" id="rTo">${options}</select></label>
                <p class="sx-sub">Moves all of the first person's open tickets to the second. Tickets beyond the recipient's maximum open-ticket limit stay where they are.</p>`,
            onOpen: ({ dialog }) => { const to = dialog.querySelector("#rTo"); if (to.options.length > 1) to.selectedIndex = 1; },
            actions: [{ label: "Cancel" }, { label: "Reassign", kind: "primary", onClick: async ({ dialog }) => {
                const from = dialog.querySelector("#rFrom").value, to = dialog.querySelector("#rTo").value;
                if (from === to) { toast("Choose two different people.", "warning"); return true; }
                const result = await api("/approvals/reassign", { method: "POST", body: { from_user_id: from, to_user_id: to } });
                if (!result) return true;
                toast(`${result.moved} ticket(s) reassigned${result.skipped ? `, ${result.skipped} skipped (limit reached)` : ""}.`, "success");
                loadTeam();
            } }]
        });
    });

    async function refreshAll() {
        await Promise.all([loadSummary(), loadPending(), loadTeam()]);
        SX.refreshSummary();
    }
    await refreshAll();
    setInterval(() => { if (!document.hidden && !st.busy) { loadSummary(); loadTeam(); } }, 30000);
})();
