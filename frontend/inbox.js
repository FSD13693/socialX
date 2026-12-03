/* SocialX Inbox: queue + conversation + Customer 360. */
(async function () {
    const { api, esc, chip, toast, modal, timeAgo, fmtDateTime, safeUrl, initials, debounce } = SX;
    const me = await SX.boot({ nav: "inbox" });
    if (!me) return;
    const caps = me.capabilities;

    const LANGS = ["English", "Hindi", "Marathi", "Tamil", "Telugu", "Kannada", "Bengali", "Gujarati", "Malayalam", "Punjabi", "Urdu", "Odia"];
    const TONES = ["Empathetic", "Formal", "Friendly", "Concise"];
    const TABS = [["all", "All"], ["negative", "Negative"], ["leadership", "Leadership"], ["unassigned", "Unassigned"], ["mine", "Mine"]];
    const SENTIMENT = { negative: ["neg", "Negative"], positive: ["pos", "Positive"], neutral: ["neu", "Neutral"] };

    const st = {
        tab: "all", search: "", platform: "", rows: [], counts: {}, selected: null, detail: null, profile: null,
        tab360: "Timeline", tone: "Empathetic", variant: 0, text: "", fromTemplate: false, templateName: "",
        draftId: null, coaching: null, guard: null, busy: false, channelsLoaded: false
    };
    const $ = id => document.getElementById(id);
    const sentChip = value => {
        const [tone, label] = SENTIMENT[value] || SENTIMENT.neutral;
        return chip(label, tone);
    };

    /* ----- top bar ----- */
    const fullName = [me.user.first_name, me.user.last_name].filter(Boolean).join(" ") || me.user.username;
    $("topAvatar").textContent = initials(fullName);
    $("topName").textContent = fullName;
    $("topRole").textContent = me.role_label;
    const langSelect = $("languagePref");
    langSelect.innerHTML = LANGS.map(name => `<option value="${name}">My language: ${name}</option>`).join("");
    const stored = me.user.language_preference;
    langSelect.value = LANGS.includes(stored) ? stored : "English";
    langSelect.addEventListener("change", async () => {
        if (await api("/workspace/preferences", { method: "PUT", body: { language_preference: langSelect.value } })) toast("Language preference saved.", "success");
    });
    let availability = me.availability;
    const paintPresence = () => {
        const button = $("presenceBtn");
        button.textContent = availability === "away" ? "● Away" : "● Available";
        button.className = `sx-chip ${availability === "away" ? "warn" : "pos"} sx-chip-lg`;
        button.style.cssText = "border:0;font-weight:600";
    };
    paintPresence();
    $("presenceBtn").addEventListener("click", async () => {
        const next = availability === "away" ? "available" : "away";
        if (await api("/workspace/presence", { method: "PUT", body: { availability: next } })) { availability = next; paintPresence(); }
    });
    $("searchBox").addEventListener("input", debounce(event => { st.search = event.target.value.trim(); loadQueue(); }, 300));
    $("channelFilter").addEventListener("change", event => { st.platform = event.target.value; loadQueue(); });

    /* ----- queue ----- */
    function renderTabs() {
        $("queueTabs").innerHTML = TABS.map(([key, label]) =>
            `<button type="button" class="sx-pill${st.tab === key ? " is-active" : ""}" data-tab="${key}">${label} <b>${st.counts[key] ?? 0}</b></button>`).join("");
    }
    $("queueTabs").addEventListener("click", event => {
        const button = event.target.closest("[data-tab]");
        if (!button) return;
        st.tab = button.dataset.tab;
        loadQueue();
    });

    function queueRow(row) {
        const sla = row.sla;
        const chips = [sentChip(row.sentiment)];
        if (row.leadership.length) chips.push(chip("Leadership", "warn"));
        if (row.language) chips.push(chip(`${row.language} → EN`, "blue"));
        return `<button type="button" class="sx-queue-row${row.id === st.selected ? " is-active" : ""}" data-open="${esc(row.id)}">
            <div class="top"><div class="sx-avatar sx-avatar-sq">${esc(row.channel_code)}</div>
            <div style="flex:1;min-width:0"><div class="name"><b>${esc(row.customer.name)}</b><span class="sx-sla ${esc(sla.tone)}">${esc(sla.label)}</span></div>
            <div class="kind">${esc(row.kind_label)} · ${esc(row.platform_label)}</div>
            <div class="text">${esc(row.text || "No message content")}</div>
            <div class="chips">${chips.join("")}</div></div></div></button>`;
    }

    async function loadQueue() {
        const params = new URLSearchParams({ tab: st.tab, limit: "100" });
        if (st.search) params.set("search", st.search);
        if (st.platform) params.set("platform", st.platform);
        const data = await api(`/inbox/queue?${params}`);
        if (!data) { $("queueList").innerHTML = `<div class="sx-empty">Couldn't load the queue.</div>`; return; }
        st.rows = data.data;
        st.counts = data.counts;
        if (!st.channelsLoaded) {
            $("channelFilter").innerHTML = `<option value="">All channels (${data.platforms.length})</option>` +
                data.platforms.map(item => `<option value="${esc(item.name)}">${esc(item.display_name)}</option>`).join("");
            st.channelsLoaded = true;
        }
        renderTabs();
        $("queueSorted").textContent = `Sorted by ${data.sorted_by}`;
        $("queueTotal").textContent = data.total ? `${data.total} item${data.total === 1 ? "" : "s"}` : "";
        $("queueList").innerHTML = data.data.length
            ? data.data.map(queueRow).join("")
            : `<div class="sx-empty"><b>Nothing here yet</b>${st.search ? "No results match your search." : "New comments, messages and mentions from connected accounts appear here."}</div>`;
        if (!st.selected && data.data.length) selectInteraction(data.data[0].id);
        else if (!st.selected) { renderEmptyConvo(); $("panel360").innerHTML = ""; }
    }
    $("queueList").addEventListener("click", event => {
        const row = event.target.closest("[data-open]");
        if (row) selectInteraction(row.dataset.open);
    });

    function renderEmptyConvo() {
        $("convo").innerHTML = `<div class="sx-empty" style="margin:auto"><b>No conversation selected</b>Select an item from the queue to read it, add notes and reply.</div>`;
    }

    /* ----- conversation ----- */
    async function selectInteraction(id) {
        st.selected = id;
        document.querySelectorAll(".sx-queue-row").forEach(el => el.classList.toggle("is-active", el.dataset.open === id));
        history.replaceState(null, "", `#interaction=${id}`);
        $("convo").innerHTML = `<div class="sx-spinner" role="status" aria-label="Loading conversation"></div>`;
        $("panel360").innerHTML = `<div class="sx-spinner" role="status"></div>`;
        const detail = await api(`/inbox/interactions/${id}`);
        if (!detail || st.selected !== id) return;
        st.detail = detail;
        const draft = detail.drafts.find(item => item.responding_to_interaction_id === id && ["draft", "failed"].includes(item.status));
        st.draftId = draft ? draft.id : null;
        st.text = draft ? draft.content : "";
        st.coaching = draft ? draft.coaching_note : null;
        st.fromTemplate = false;
        st.templateName = "";
        st.guard = null;
        renderConvo();
        loadProfile(detail.customer.id);
        if (detail.can_reply && !draft && caps.use_drafts && caps.reply) await fetchTemplate(false);
        else runGuard();
    }

    function messageHtml(message, detail) {
        if (message.type === "agent") {
            return `<div class="sx-msg agent"><div class="meta"><span>${esc(message.author)} · ${message.private ? "Private reply" : "Public reply"}</span><span>${esc(fmtDateTime(message.timestamp))}</span></div><div class="body">${esc(message.text)}</div></div>`;
        }
        if (message.type === "note") {
            return `<div class="sx-msg note"><b>Internal note · ${esc(message.author)}:</b> ${esc(message.text)}</div>`;
        }
        if (message.hidden) {
            return `<div class="sx-msg hidden-abuse"><span><b style="color:#9A3412">Abusive reply hidden</b> · ${esc(message.handle || message.author)} — “${esc(message.masked_text)}” — hidden in the inbox, not routed for reply, logged for review.</span>
                <button type="button" class="sx-btn sx-btn-sm" data-block="${esc(message.id)}" data-customer-handle="${esc(message.handle || "")}">Block customer</button></div>`;
        }
        const language = message.language && message.language !== "English"
            ? `<span style="color:#0B5BC5;font-weight:600">Detected language: ${esc(message.language)}</span>` : "";
        return `<div class="sx-msg"><div class="meta"><span>${esc(message.platform_label)} · ${esc(message.kind_label)} · ${esc(message.author)} · ${esc(fmtDateTime(message.timestamp))}</span>${language}</div>
            <div class="body">${esc(message.text)}</div></div>`;
    }

    function renderConvo() {
        const d = st.detail;
        if (!d) return;
        const it = d.interaction;
        const ticketLine = d.ticket ? `#${esc(d.ticket.number)} · ${esc(d.ticket.status.replaceAll("_", " "))}` : "No ticket yet";
        const chips = d.chips.map(item => chip(item.text, item.tone, "sx-chip-lg")).join("");
        const dup = d.duplicates[0];
        const dupHtml = dup ? `<div class="sx-alert warn sx-between" id="dupBox"><span><b>Same customer, new handle?</b> ${esc(dup.handle)} on ${esc(dup.platform || "another channel")} ${dup.latest_at ? `posted ${esc(timeAgo(dup.latest_at))}` : ""} (${dup.match_percent}% match: ${esc(dup.reasons.join(", "))}).</span>
            <span class="sx-wrap"><button type="button" class="sx-btn sx-btn-dark sx-btn-md" data-act="merge">Merge into profile</button><button type="button" class="sx-btn sx-btn-md" data-act="not-same">Not same</button></span></div>` : "";
        const sourceLink = d.post_url ? `<a href="${safeUrl(d.post_url)}" target="_blank" rel="noopener noreferrer" class="sx-sub">Open original post ↗</a>` : "";
        $("convo").innerHTML = `
            <div class="sx-between">
                <div><div class="sx-eyebrow">${ticketLine} · ${esc(it.platform_label)} · ${esc(it.kind_label)} ${sourceLink ? "· " + sourceLink : ""}</div>
                <h1>${esc(d.customer.name)} <span>${esc(d.customer.handle || "")}</span></h1></div>
                <div class="sx-wrap">
                    <button type="button" class="sx-btn" data-act="assign">Assign</button>
                    <button type="button" class="sx-btn" data-act="escalate">Escalate</button>
                    <button type="button" class="sx-btn" data-act="close">Close</button>
                </div>
            </div>
            <div class="sx-wrap">${chips || chip("No analysis flags", "neu", "sx-chip-lg")}</div>
            ${dupHtml}
            <div class="sx-stack" id="thread">${d.messages.map(message => messageHtml(message, d)).join("")}</div>
            <form class="sx-wrap" id="noteForm" style="flex-wrap:nowrap">
                <input class="sx-input" id="noteInput" maxlength="5000" placeholder="Add an internal note for the team (not sent to the customer)" aria-label="Internal note">
                <button class="sx-btn" type="submit">Add note</button>
            </form>
            <div id="composer"></div>`;
        renderComposer();
    }

    function guardSummary() {
        const g = st.guard;
        if (!g) return { text: "Checking…", color: "#5B6478", alert: "" };
        const parts = [];
        let alertHtml = "";
        if (g.blocked) {
            alertHtml = `<div class="sx-alert bad" role="alert"><b>Blocked by abuse guard:</b> “${esc(g.hit)}” is on the abusive-language list. This reply can't be posted by anyone — agent, supervisor or admin. Rephrase it${caps.use_drafts ? ", or click <b>Regenerate</b> for a clean draft" : ""}. Attempt logged.</div>`;
            return { text: "✕ Abuse guard: blocked", color: "#9A3412", alert: alertHtml };
        }
        parts.push("✓ Abuse guard: clean");
        parts.push(g.pii.length ? `PII: ${g.pii.join(", ")} found` : "PII: clean");
        if (g.over_limit) alertHtml += `<div class="sx-alert bad">This reply is over the ${g.max_length}-character limit for this channel.</div>`;
        if (g.approval.reasons.length) {
            alertHtml += `<div class="sx-alert warn"><b>${g.approval.required ? "Needs approval" : "Approval rule matched"}:</b> ${esc(g.approval.reasons.join("; "))}${g.approval.required ? ` — will go to a ${esc(g.approval.required_role_label)}.` : " — you can send it directly."}</div>`;
        }
        return { text: parts.join(" · "), color: g.pii.length ? "#B45309" : "#166534", alert: alertHtml };
    }

    function renderComposer() {
        const d = st.detail;
        const root = $("composer");
        if (!root || !d) return;
        if (!caps.reply) {
            root.innerHTML = `<div class="sx-note">Your role can read this conversation but isn't permitted to reply.</div>`;
            return;
        }
        if (!d.can_reply) {
            root.innerHTML = `<div class="sx-note">Replying isn't available for ${esc(d.interaction.kind_label.toLowerCase())}s on ${esc(d.interaction.platform_label)} yet. You can still add notes, assign, escalate or close.</div>`;
            return;
        }
        const drafts = d.drafts.filter(item => item.responding_to_interaction_id === d.interaction.id && item.status !== "published");
        const waiting = drafts.find(item => item.status === "pending_approval");
        const draftChips = drafts.map(item => `<div class="sx-mini-card"><div class="sx-between"><b>${esc(item.status.replaceAll("_", " "))}</b><span class="sx-sub">${esc(item.agent)}</span></div>
            <div>${esc(item.content)}</div>${item.approval_reason ? `<div class="sx-sub">Approval: ${esc(item.approval_reason)}</div>` : ""}
            ${item.error_message ? `<div style="color:#9A3412">${esc(item.error_message)}</div>` : ""}</div>`).join("");
        const tonePills = caps.use_drafts
            ? `<div class="sx-wrap"><span class="sx-sub" style="font-weight:600">Draft tone</span>${TONES.map(tone => `<button type="button" class="sx-pill${st.tone === tone ? " is-active" : ""}" data-tone="${tone}">${tone}</button>`).join("")}
               <span class="sx-sub" style="margin-left:auto">${st.templateName ? `Template: ${esc(st.templateName)}` : ""}</span></div>` : "";
        root.innerHTML = `<div class="sx-composer" id="composerBox">
            ${st.coaching ? `<div class="sx-alert info"><b>Supervisor coaching note:</b> ${esc(st.coaching)}</div>` : ""}
            ${waiting ? `<div class="sx-alert info">A reply is waiting for approval. You can keep drafting a new one.</div>` : ""}
            ${tonePills}
            <label for="reply" class="sx-label">Reply · ${esc(d.reply_mode)} · ${esc(d.interaction.platform_label)} ${d.reply_mode === "private" ? "(sent as a private message)" : "(posted publicly)"}</label>
            <textarea id="reply" class="sx-textarea" placeholder="Write a reply…"></textarea>
            <div id="guardAlert" class="sx-stack"></div>
            <div class="sx-wrap">
                <span id="guardStatus" class="sx-sub" style="font-weight:600"></span>
                <span class="sx-sub" id="charCount"></span>
                <span style="margin-left:auto" class="sx-wrap">
                    ${caps.use_drafts ? '<button type="button" class="sx-btn" data-act="regen">Regenerate</button>' : ""}
                    <button type="button" class="sx-btn" data-act="save-draft">Save draft</button>
                    <button type="button" class="sx-btn sx-btn-primary" id="sendBtn" data-act="send">Send</button>
                </span>
            </div>
            ${draftChips ? `<div class="sx-stack"><div class="sx-sub" style="font-weight:600">Saved replies on this thread</div>${draftChips}</div>` : ""}
        </div>`;
        const textarea = $("reply");
        textarea.value = st.text;
        textarea.addEventListener("input", () => {
            st.text = textarea.value;
            st.fromTemplate = st.fromTemplate && true;
            paintGuard();
            guardDebounced();
        });
        paintGuard();
    }

    function paintGuard() {
        const box = $("composerBox");
        if (!box) return;
        const summary = guardSummary();
        $("guardAlert").innerHTML = summary.alert;
        const status = $("guardStatus");
        status.textContent = summary.text;
        status.style.color = summary.color;
        const max = st.detail.max_length;
        $("charCount").textContent = `· ${st.text.length}${max ? `/${max}` : ""}`;
        box.classList.toggle("blocked", Boolean(st.guard?.blocked));
        const send = $("sendBtn");
        const needs = st.guard?.approval?.required;
        send.textContent = needs ? "Send for approval" : "Send";
        send.disabled = st.busy || !st.text.trim() || Boolean(st.guard?.blocked) || Boolean(st.guard?.over_limit);
        box.querySelectorAll('[data-act="save-draft"]').forEach(button => { button.disabled = st.busy || !st.text.trim(); });
    }

    async function runGuard() {
        if (!st.detail || !st.detail.can_reply) return;
        const text = st.text;
        const result = await api("/inbox/guard/check", { method: "POST", body: { content: text, interaction_id: st.detail.interaction.id }, quiet: true });
        if (result && text === st.text) { st.guard = result; paintGuard(); }
    }
    const guardDebounced = debounce(runGuard, 250);

    async function fetchTemplate(bumpVariant) {
        if (bumpVariant) st.variant += 1;
        const id = st.detail.interaction.id;
        const data = await api(`/inbox/interactions/${id}/templates?tone=${encodeURIComponent(st.tone)}&variant=${st.variant}`, { quiet: true });
        if (!data || st.detail.interaction.id !== id) return;
        st.text = data.text;
        st.fromTemplate = true;
        st.templateName = data.template;
        renderComposer();
        runGuard();
    }

    async function ensureTicket() {
        const d = st.detail;
        if (d.ticket) return d.ticket;
        const ticket = await api("/tickets", { method: "POST", body: { primary_interaction_id: d.interaction.id } });
        if (!ticket) return null;
        d.ticket = { id: ticket.id, number: ticket.ticket_number, status: ticket.status };
        return d.ticket;
    }

    async function persistDraft() {
        const ticket = await ensureTicket();
        if (!ticket) return null;
        const d = st.detail;
        const result = st.draftId
            ? await api(`/responses/${st.draftId}`, { method: "PUT", body: { content: st.text }, throwOnError: true })
            : await api("/responses", {
                method: "POST", throwOnError: true,
                body: { ticket_id: ticket.id, responding_to_interaction_id: d.interaction.id, content: st.text,
                    is_private_message: d.reply_mode === "private", draft_source: st.fromTemplate ? "template" : "manual" }
            });
        st.draftId = result.id;
        return result;
    }

    async function afterChange(message) {
        if (message) toast(message, "success");
        const id = st.selected;
        await loadQueue();
        SX.refreshSummary();
        if (id === st.selected) { st.detail = null; await selectInteraction(id); }
    }

    async function withBusy(fn) {
        if (st.busy) return;
        st.busy = true; paintGuard();
        try { await fn(); } catch (error) { toast(error.message, "danger"); runGuard(); } finally { st.busy = false; paintGuard(); }
    }

    function actionSaveDraft() {
        return withBusy(async () => { if (await persistDraft()) await afterChange("Draft saved."); });
    }

    function actionSend() {
        return withBusy(async () => {
            const draft = await persistDraft();
            if (!draft) return;
            if (st.guard?.approval?.required) {
                const submitted = await api(`/responses/${draft.id}/submit`, { method: "POST", body: {}, throwOnError: true });
                await afterChange(`Sent for approval to a ${submitted.required_role === "manager" ? "Manager" : "Supervisor"}.`);
            } else {
                await api(`/responses/${draft.id}/send`, { method: "POST", body: {}, throwOnError: true });
                await afterChange("Reply sent.");
            }
        });
    }

    /* ----- thread actions ----- */
    async function actionAssign() {
        const d = st.detail;
        let options = `<option value="${esc(me.user.id)}">Me (${esc(fullName)})</option>`;
        if (caps.approve) {
            const team = await api("/approvals/team", { quiet: true });
            if (team) options += team.data.filter(item => item.id !== me.user.id).map(item => `<option value="${esc(item.id)}">${esc(item.name)} · ${esc(item.role_label)} (${item.open} open)</option>`).join("");
        }
        modal({
            title: "Assign conversation",
            body: `<label class="sx-label">Assign to<select class="sx-select" id="assignTo">${options}</select></label>
                <p class="sx-sub">A ticket is created automatically if this conversation doesn't have one. Agents with a maximum open-ticket limit can't be over-assigned.</p>`,
            actions: [{ label: "Cancel" }, { label: "Assign", kind: "primary", onClick: async ({ dialog }) => {
                const result = await api(`/inbox/interactions/${d.interaction.id}/assign`, { method: "POST", body: { user_id: dialog.querySelector("#assignTo").value }, quiet: true, throwOnError: true }).catch(error => { toast(error.message, "danger"); return null; });
                if (!result) return true;
                await afterChange(`Assigned to ${result.assigned_to}.`);
            } }]
        });
    }

    function actionEscalate() {
        const d = st.detail;
        modal({
            title: "Escalate to a supervisor",
            body: `<label class="sx-label">Reason (optional)<textarea class="sx-textarea" id="escReason" maxlength="500" placeholder="Why does this need a supervisor?"></textarea></label>
                <p class="sx-sub">The ticket becomes urgent and an internal note is added to the thread.</p>`,
            actions: [{ label: "Cancel" }, { label: "Escalate", kind: "primary", onClick: async ({ dialog }) => {
                const result = await api(`/inbox/interactions/${d.interaction.id}/escalate`, { method: "POST", body: { reason: dialog.querySelector("#escReason").value } });
                if (!result) return true;
                await afterChange(result.escalated_to ? `Escalated to ${result.escalated_to}.` : "Escalated.");
            } }]
        });
    }

    function actionClose() {
        const d = st.detail;
        modal({
            title: "Close conversation",
            body: `<label class="sx-label">Resolution summary (required)<textarea class="sx-textarea" id="closeSummary" maxlength="2000" placeholder="How was this resolved?"></textarea></label>`,
            actions: [{ label: "Cancel" }, { label: "Close ticket", kind: "primary", onClick: async ({ dialog }) => {
                const summary = dialog.querySelector("#closeSummary").value.trim();
                if (!summary) { toast("Enter a resolution summary.", "warning"); return true; }
                const result = await api(`/inbox/interactions/${d.interaction.id}/close`, { method: "POST", body: { resolution_summary: summary } });
                if (!result) return true;
                await afterChange("Conversation closed.");
            } }]
        });
    }

    $("convo").addEventListener("click", async event => {
        const tone = event.target.closest("[data-tone]");
        if (tone) { st.tone = tone.dataset.tone; st.variant = 0; fetchTemplate(false); return; }
        const act = event.target.closest("[data-act]")?.dataset.act;
        const d = st.detail;
        if (act === "regen") fetchTemplate(true);
        else if (act === "save-draft") actionSaveDraft();
        else if (act === "send") actionSend();
        else if (act === "assign") actionAssign();
        else if (act === "escalate") actionEscalate();
        else if (act === "close") actionClose();
        else if (act === "merge" && d.duplicates[0]) {
            const ok = await api("/inbox/duplicates/merge", { method: "POST", body: { primary_customer_id: d.customer.id, secondary_customer_id: d.duplicates[0].customer_id } });
            if (ok) afterChange("Profiles linked — the timeline now includes both handles.");
        } else if (act === "not-same" && d.duplicates[0]) {
            if (await api("/inbox/duplicates/dismiss", { method: "POST", body: { primary_customer_id: d.customer.id, secondary_customer_id: d.duplicates[0].customer_id } })) {
                d.duplicates.shift(); renderConvo();
            }
        }
        const block = event.target.closest("[data-block]");
        if (block) {
            const hidden = d.messages.find(item => item.id === block.dataset.block);
            const customerId = hidden ? await findCustomerForInteraction(hidden.id) : null;
            if (customerId && await SX.confirm("Block this customer? Their future messages will be hidden from the inbox.", { confirmLabel: "Block customer" })) {
                if (await api(`/inbox/customers/${customerId}/block`, { method: "POST", body: {} })) toast("Customer blocked.", "success");
                afterChange();
            }
        }
    });
    $("convo").addEventListener("submit", async event => {
        if (event.target.id !== "noteForm") return;
        event.preventDefault();
        const input = $("noteInput");
        const content = input.value.trim();
        if (!content) return;
        if (await api(`/inbox/interactions/${st.detail.interaction.id}/notes`, { method: "POST", body: { content } })) {
            input.value = "";
            const keep = st.text;
            await afterChange("Note added.");
            if (keep && st.text !== keep) { st.text = keep; renderComposer(); runGuard(); }
        }
    });

    async function findCustomerForInteraction(interactionId) {
        const found = await api(`/inbox/interactions/${interactionId}`, { quiet: true });
        return found ? found.customer.id : null;
    }

    /* ----- Customer 360 ----- */
    async function loadProfile(customerId) {
        const profile = await api(`/inbox/customers/${customerId}/profile`, { quiet: true });
        if (!profile || st.detail?.customer.id !== customerId) return;
        st.profile = profile;
        render360();
    }

    const STATUS_TONE = { done: "pos", fulfilled: "pos", delivered: "pos", resolved: "pos", closed: "pos", pending: "warn", breached: "neg", missed: "neg" };
    const statusChip = status => status ? chip(status, STATUS_TONE[String(status).toLowerCase().split(" ")[0]] || "warn") : "";

    function timelineHtml(profile) {
        if (!profile.timeline.length) return `<div class="sx-empty">No history yet.</div>`;
        return profile.timeline.map(item => {
            const tone = item.tone === "order" ? "blue" : item.tone === "commitment" ? "warn" : item.tone === "reply" ? "pos" : item.sentiment === "negative" ? "neg" : "neu";
            return `<div class="sx-tl-row"><span class="sx-tl-ch sx-chip ${tone}" style="border-radius:6px">${esc(item.channel)}</span>
                <div class="sx-tl-body"><b>${esc(item.what)}</b><div style="color:#374151">${esc(item.detail)}</div><div class="sx-sub">${esc(fmtDateTime(item.at))}${item.sentiment ? " · " + esc(item.sentiment.charAt(0).toUpperCase() + item.sentiment.slice(1)) : ""}</div></div></div>`;
        }).join("");
    }

    function render360() {
        const p = st.profile;
        const root = $("panel360");
        if (!p) { root.innerHTML = ""; return; }
        const c = p.customer;
        const contact = [c.contact.email, c.contact.phone].filter(Boolean).join(" · ");
        let body = "";
        if (st.tab360 === "Timeline") body = timelineHtml(p);
        else if (st.tab360 === "Tickets") {
            body = p.tickets.length ? `<div class="sx-stack" style="gap:8px">${p.tickets.map(item => `<div class="sx-mini-card"><div class="sx-between"><b>${esc(item.number)} · ${esc(item.channel)}</b>${statusChip(item.status.replaceAll("_", " "))}</div><div>${esc(item.subject || "")}</div><div class="sx-sub">${esc(item.priority)} priority · opened ${esc(timeAgo(item.opened_at))}</div></div>`).join("")}</div>` : `<div class="sx-empty">No tickets for this customer.</div>`;
        } else {
            body = p.orders.length ? `<div class="sx-stack" style="gap:8px">${p.orders.map(item => `<div class="sx-mini-card"><div class="sx-between"><b>${esc(item.title)}</b><b>${esc(item.amount || "")}</b></div><div class="sx-sub">${esc(item.detail || "")}</div><div class="sx-between">${statusChip(item.status)}<button type="button" class="sx-link-btn" data-del-record="${esc(item.id)}">Remove</button></div></div>`).join("")}</div>` : `<div class="sx-empty">No orders recorded. Add one below.</div>`;
        }
        const commitments = p.commitments.length ? `<div class="sx-commit"><h3>COMMITMENTS MADE TO THIS CUSTOMER</h3>${p.commitments.map(item => `<div class="sx-commit-row"><div><b>${esc(item.title)}</b><div class="sx-muted">${esc(item.detail || "")}</div></div>
            <div style="text-align:right">${statusChip(item.status || "Pending")}${(item.status || "").toLowerCase() !== "done" ? `<div><button type="button" class="sx-link-btn" data-done-record="${esc(item.id)}">Mark done</button></div>` : ""}</div></div>`).join("")}</div>` : "";
        root.innerHTML = `
            <div class="sx-wrap" style="flex-wrap:nowrap;gap:12px">
                <div class="sx-avatar sx-avatar-lg">${esc(c.initials)}</div>
                <div><b style="font-size:15px">${esc(c.name)}</b><div class="sx-sub">${esc(c.subtitle || "Customer profile")}</div>${contact ? `<div class="sx-sub">${esc(contact)}</div>` : ""}</div>
            </div>
            <div class="sx-stat4">
                <div><b>${p.stats.contacts}</b><div>Contacts</div></div><div><b>${p.stats.channels}</b><div>Channels</div></div>
                <div><b>${p.stats.open_tickets}</b><div>Open tickets</div></div><div><b>${p.stats.followers >= 1000 ? (p.stats.followers / 1000).toFixed(1).replace(".0", "") + "k" : p.stats.followers}</b><div>Followers</div></div>
            </div>
            ${p.handles.length > 1 ? `<div class="sx-wrap">${p.handles.map(item => chip(`${item.platform || "?"} · ${item.handle}`, "blue")).join("")}</div>` : ""}
            ${commitments}
            <div class="sx-seg" role="tablist">${["Timeline", "Tickets", "Orders"].map(name => `<button role="tab" type="button" class="${st.tab360 === name ? "is-active" : ""}" data-t360="${name}">${name}</button>`).join("")}</div>
            <div id="tab360Body" style="max-height:340px;overflow-y:auto">${body}</div>
            <div class="sx-field"><label class="sx-label" style="font-weight:600" for="quickAdd">ADD DETAILS (ORDER / EMAIL / PHONE)</label>
                <input class="sx-input" id="quickAdd" maxlength="255" placeholder="Type an order ID, email or phone and press Enter"></div>
            <div class="sx-wrap"><button type="button" class="sx-btn sx-btn-sm sx-btn-dashed" data-add-detail>+ City / order / commitment</button>
                <button type="button" class="sx-btn sx-btn-sm ${c.blocked ? "" : "sx-btn-danger"}" data-block-customer="${c.blocked ? "unblock" : "block"}">${c.blocked ? "Unblock customer" : "Block customer"}</button></div>`;
    }

    $("panel360").addEventListener("click", async event => {
        const tab = event.target.closest("[data-t360]");
        if (tab) { st.tab360 = tab.dataset.t360; render360(); return; }
        const done = event.target.closest("[data-done-record]");
        if (done) { if (await api(`/inbox/records/${done.dataset.doneRecord}`, { method: "PUT", body: { status: "Done" } })) loadProfile(st.detail.customer.id); return; }
        const del = event.target.closest("[data-del-record]");
        if (del) { if (await api(`/inbox/records/${del.dataset.delRecord}`, { method: "DELETE" })) loadProfile(st.detail.customer.id); return; }
        if (event.target.closest("[data-add-detail]")) { addDetailModal(); return; }
        const blockBtn = event.target.closest("[data-block-customer]");
        if (blockBtn) {
            const blocking = blockBtn.dataset.blockCustomer === "block";
            if (!(await SX.confirm(blocking ? "Block this customer? Their future messages will be hidden from the inbox." : "Unblock this customer?", { confirmLabel: blocking ? "Block" : "Unblock" }))) return;
            if (await api(`/inbox/customers/${st.profile.customer.id}/block`, { method: blocking ? "POST" : "DELETE", body: blocking ? {} : null })) {
                toast(blocking ? "Customer blocked." : "Customer unblocked.", "success");
                await loadProfile(st.detail.customer.id);
                loadQueue();
            }
        }
    });
    $("panel360").addEventListener("keydown", async event => {
        if (event.key !== "Enter" || event.target.id !== "quickAdd") return;
        event.preventDefault();
        const value = event.target.value.trim();
        if (!value) return;
        if (await api(`/inbox/customers/${st.profile.customer.id}/quick-add`, { method: "POST", body: { value } })) {
            toast("Detail added to the customer profile.", "success");
            loadProfile(st.detail.customer.id);
        }
    });

    function addDetailModal() {
        const customerId = st.profile.customer.id;
        modal({
            title: "Add customer detail",
            body: `<label class="sx-label">Type<select class="sx-select" id="dKind">
                    <option value="city">City</option><option value="order">Order</option><option value="commitment">Commitment (promise made)</option>
                    <option value="email">Email</option><option value="phone">Phone</option></select></label>
                <label class="sx-label"><span id="dTitleLabel">City</span><input class="sx-input" id="dTitle" maxlength="255"></label>
                <label class="sx-label">Details (optional)<input class="sx-input" id="dDetail" maxlength="2000" placeholder="e.g. source, who promised it"></label>
                <div class="sx-row" style="gap:12px"><label class="sx-label" style="flex:1">Amount<input class="sx-input" id="dAmount" maxlength="50" placeholder="₹42,900"></label>
                <label class="sx-label" style="flex:1">Status<input class="sx-input" id="dStatus" maxlength="100" placeholder="Pending / Dispatched"></label></div>`,
            onOpen: ({ dialog }) => {
                const kind = dialog.querySelector("#dKind");
                const labels = { city: "City", order: "Order name / ID", commitment: "Promise", email: "Email address", phone: "Phone number" };
                kind.addEventListener("change", () => { dialog.querySelector("#dTitleLabel").textContent = labels[kind.value]; });
            },
            actions: [{ label: "Cancel" }, { label: "Save", kind: "primary", onClick: async ({ dialog }) => {
                const kind = dialog.querySelector("#dKind").value;
                const title = dialog.querySelector("#dTitle").value.trim();
                if (!title) { toast("Enter a value.", "warning"); return true; }
                const detail = dialog.querySelector("#dDetail").value.trim() || null;
                const body = ["city", "email", "phone"].includes(kind)
                    ? { kind: "contact", title: kind, detail: title }
                    : { kind, title, detail, amount: dialog.querySelector("#dAmount").value.trim() || null, status: dialog.querySelector("#dStatus").value.trim() || null };
                if (!(await api(`/inbox/customers/${customerId}/records`, { method: "POST", body }))) return true;
                toast("Detail saved.", "success");
                loadProfile(customerId);
            } }]
        });
    }

    /* ----- start ----- */
    const hash = new URLSearchParams(location.hash.replace(/^#/, "")).get("interaction");
    if (hash) st.selected = hash;
    renderTabs();
    await loadQueue();
    if (st.selected && !st.detail) selectInteraction(st.selected);
    setInterval(() => { if (!document.hidden && !st.busy) loadQueue(); }, 45000);
})();
