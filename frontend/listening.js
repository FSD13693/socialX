/* SocialX Listening setup. */
(async function () {
    const { api, esc, chip, toast, modal, debounce } = SX;
    const me = await SX.boot({ nav: "listening", capability: "edit_listening" });
    if (!me) return;
    const $ = id => document.getElementById(id);
    const TYPE_LABEL = { brand: "Brand", leadership: "Leadership", hashtag: "Hashtag", competitor: "Competitor" };
    const TYPE_TONE = { brand: "blue", leadership: "warn", hashtag: "pos", competitor: "neu" };
    const st = { entities: [], previewTab: "discarded" };

    /* ----- entities ----- */
    async function loadEntities() {
        const data = await api("/listening/entities");
        if (!data) return;
        st.entities = data.data;
        $("entities").innerHTML = data.data.length ? data.data.map(entity => `
            <div class="sx-entity" style="${entity.is_active ? "" : "opacity:.55"}">
                <div class="who">${chip(entity.type_label, TYPE_TONE[entity.entity_type] || "neu")}<div style="font-weight:600;margin-top:6px">${esc(entity.name)}${entity.is_active ? "" : " (paused)"}</div>
                    <div class="sx-wrap" style="margin-top:6px"><button type="button" class="sx-link-btn" data-edit="${esc(entity.id)}">Edit</button><button type="button" class="sx-link-btn" data-delete="${esc(entity.id)}" style="color:#9A3412">Delete</button></div></div>
                <div class="terms">
                    <div class="sx-wrap"><span class="sx-term-label">Match</span>${entity.include_terms.map(term => `<span class="sx-term">${esc(term)}</span>`).join("")}</div>
                    <div class="sx-wrap"><span class="sx-term-label">Exclude</span>${entity.exclude_terms.length ? entity.exclude_terms.map(term => `<span class="sx-term ex">${esc(term)}</span>`).join("") : '<span class="sx-sub">none</span>'}</div>
                </div>
                <div class="vol"><b style="font-size:15px;color:#111827">${entity.volume_per_day}</b><br>mentions / day</div></div>`).join("")
            : `<div class="sx-empty"><b>Nothing is being tracked yet</b>Add your brand, leaders, campaign hashtags and competitors. Until then every captured mention is kept.</div>`;
    }
    $("entities").addEventListener("click", async event => {
        const edit = event.target.closest("[data-edit]");
        if (edit) { entityModal(st.entities.find(item => item.id === edit.dataset.edit)); return; }
        const del = event.target.closest("[data-delete]");
        if (del && await SX.confirm("Delete this tracked entity? Past mentions are kept.", { confirmLabel: "Delete" })) {
            if (await api(`/listening/entities/${del.dataset.delete}`, { method: "DELETE" })) { toast("Entity deleted.", "success"); refresh(); }
        }
    });
    $("addEntity").addEventListener("click", () => entityModal(null));

    const splitTerms = value => value.split(/[\n,]/).map(item => item.trim()).filter(Boolean);
    function entityModal(entity) {
        modal({
            title: entity ? "Edit tracked entity" : "Add tracked entity",
            body: `<label class="sx-label">Type<select class="sx-select" id="eType">${Object.entries(TYPE_LABEL).map(([value, label]) => `<option value="${value}" ${entity?.entity_type === value ? "selected" : ""}>${label}</option>`).join("")}</select></label>
                <label class="sx-label">Name<input class="sx-input" id="eName" maxlength="255" value="${esc(entity?.name || "")}" placeholder="e.g. Vikram Shah · CEO"></label>
                <label class="sx-label">Match terms (comma or line separated)<textarea class="sx-textarea" id="eInclude" style="min-height:70px" placeholder="Acme Home, @AcmeHome, #AcmeAtHome">${esc((entity?.include_terms || []).join(", "))}</textarea></label>
                <label class="sx-label">Exclude terms — ignore a mention when these also appear<textarea class="sx-textarea" id="eExclude" style="min-height:60px" placeholder="Acme Corp (US), cricketer">${esc((entity?.exclude_terms || []).join(", "))}</textarea></label>
                <label class="sx-toggle"><span>Active<small>Paused entities are ignored by the filter</small></span><input type="checkbox" id="eActive" ${entity?.is_active === false ? "" : "checked"}></label>`,
            actions: [{ label: "Cancel" }, { label: "Save entity", kind: "primary", onClick: async ({ dialog }) => {
                const body = {
                    entity_type: dialog.querySelector("#eType").value, name: dialog.querySelector("#eName").value.trim(),
                    include_terms: splitTerms(dialog.querySelector("#eInclude").value), exclude_terms: splitTerms(dialog.querySelector("#eExclude").value),
                    is_active: dialog.querySelector("#eActive").checked
                };
                if (!body.name || !body.include_terms.length) { toast("Enter a name and at least one match term.", "warning"); return true; }
                const result = await api(entity ? `/listening/entities/${entity.id}` : "/listening/entities", { method: entity ? "PUT" : "POST", body });
                if (!result) return true;
                toast("Entity saved.", "success");
                refresh();
            } }]
        });
    }

    /* ----- noise filter ----- */
    async function loadNoise() {
        const data = await api("/listening/noise-filter");
        if (!data) return;
        $("fDiscard").checked = data.discard_irrelevant;
        $("fSentiment").checked = data.require_sentiment;
        $("fAliases").checked = data.detect_aliases;
        $("fThreshold").value = data.threshold;
        $("thrValue").textContent = data.threshold;
        $("keptDay").textContent = data.kept_per_day;
        $("droppedDay").textContent = data.discarded_per_day;
    }
    const updateStats = debounce(async () => {
        const stats = await api(`/listening/noise-stats?threshold=${$("fThreshold").value}`, { quiet: true });
        if (stats) { $("keptDay").textContent = stats.kept_per_day; $("droppedDay").textContent = stats.discarded_per_day; }
    }, 200);
    $("fThreshold").addEventListener("input", () => { $("thrValue").textContent = $("fThreshold").value; updateStats(); });
    $("saveBtn").addEventListener("click", async () => {
        const result = await api("/listening/noise-filter", { method: "PUT", body: {
            discard_irrelevant: $("fDiscard").checked, require_sentiment: $("fSentiment").checked,
            detect_aliases: $("fAliases").checked, threshold: Number($("fThreshold").value)
        } });
        if (result) { toast("Saved & applied. New and existing mentions are re-evaluated immediately.", "success"); loadPreview(); SX.refreshSummary(); }
    });

    /* ----- preview ----- */
    function renderPreviewTabs() {
        $("previewTabs").innerHTML = [["kept", "Kept"], ["discarded", "Discarded"]].map(([key, label]) =>
            `<button type="button" role="tab" data-preview="${key}" class="${st.previewTab === key ? "is-active" : ""}">${label}</button>`).join("");
    }
    $("previewTabs").addEventListener("click", event => {
        const button = event.target.closest("[data-preview]");
        if (button) { st.previewTab = button.dataset.preview; renderPreviewTabs(); loadPreview(); }
    });
    async function loadPreview() {
        const data = await api(`/listening/preview?tab=${st.previewTab}`);
        if (!data) return;
        $("preview").innerHTML = data.data.length ? data.data.map(item => `<div class="sx-preview-row">
            <span class="sx-chip" style="border-radius:6px;padding:4px 7px;height:fit-content;color:#1F2A44">${esc(item.channel)}</span>
            <div style="flex:1 1 260px;font-size:13px;line-height:1.45">${esc(item.text)}<div class="sx-sub" style="margin-top:4px">${esc(item.why)}</div>
                <div style="margin-top:6px">${item.marked ? chip("Correction saved", "blue") : `<button type="button" class="sx-link-btn" data-feedback="${esc(item.interaction_id)}" data-keep="${item.kept ? "false" : "true"}">${item.kept ? "Should be discarded" : "Should be kept"}</button>`}</div></div>
            <span style="font-size:12px;font-weight:600;color:${item.kept ? "#166534" : "#475569"};white-space:nowrap">${item.kept ? "Kept" : "Discarded"} · ${item.score.toFixed(2)}</span></div>`).join("")
            : `<div class="sx-empty"><b>Nothing to show</b>${st.previewTab === "kept" ? "No kept mentions in the last 7 days." : "No mentions were discarded in the last 7 days."}</div>`;
    }
    $("preview").addEventListener("click", async event => {
        const button = event.target.closest("[data-feedback]");
        if (!button) return;
        if (await api("/listening/feedback", { method: "POST", body: { interaction_id: button.dataset.feedback, should_keep: button.dataset.keep === "true" } })) {
            toast("Correction saved — this mention now follows your decision.", "success");
            loadPreview(); updateStats(); SX.refreshSummary();
        }
    });

    /* ----- sources ----- */
    async function loadSources() {
        const data = await api("/listening/sources");
        if (!data) return;
        $("sources").innerHTML = data.data.map(item => `<div class="sx-source"><span><b>${esc(item.name)}</b><br><span class="sx-sub">${esc(item.types)}${item.accounts.length ? " · " + esc(item.accounts.join(", ")) : ""}</span></span>
            ${chip(item.status, item.tone === "good" ? "pos" : item.tone === "bad" ? "neg" : item.tone === "warn" ? "warn" : "neu")}</div>`).join("");
    }

    /* ----- test ----- */
    $("testBtn").addEventListener("click", async () => {
        const result = await api("/listening/test", { method: "POST", body: {} });
        if (!result) return;
        modal({
            title: "Test on the last 7 days",
            body: `<div class="sx-kpis" style="grid-template-columns:repeat(3,1fr)">
                <div class="sx-kpi"><div class="label">Mentions checked</div><div class="value">${result.total}</div></div>
                <div class="sx-kpi"><div class="label">Kept</div><div class="value" style="color:#166534">${result.kept}</div></div>
                <div class="sx-kpi"><div class="label">Discarded</div><div class="value">${result.discarded}</div><div class="delta">${result.abusive_hidden} abusive hidden</div></div></div>
                <table class="sx-table"><thead><tr><th>Entity</th><th>Type</th><th>Matches</th></tr></thead><tbody>
                ${result.entities.length ? result.entities.map(item => `<tr><td>${esc(item.name)}</td><td>${esc(TYPE_LABEL[item.type] || item.type)}</td><td>${item.matches}</td></tr>`).join("") : '<tr><td colspan="3" class="sx-muted">No active entities.</td></tr>'}</tbody></table>
                <p class="sx-sub">This is a dry run; nothing was changed. Use “Save & apply” to store filter changes.</p>`,
            actions: [{ label: "Close" }]
        });
    });

    async function refresh() {
        await Promise.all([loadEntities(), loadPreview(), loadNoise()]);
        SX.refreshSummary();
    }
    renderPreviewTabs();
    await Promise.all([refresh(), loadSources()]);
})();
