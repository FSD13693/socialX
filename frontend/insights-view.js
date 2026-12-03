/* Shared renderer for Insights (authenticated page and public share page). */
window.SXInsightsView = (function () {
    const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[ch]));
    const signed = value => (value == null ? "—" : `${value > 0 ? "+" : ""}${value}`);
    const nsColor = value => (value == null ? "#5B6478" : value >= 0 ? "#166534" : "#9A3412");
    const TONE = { good: "pos", bad: "neg", warn: "warn", muted: "neu" };

    function kpis(data) {
        return `<div class="sx-kpis">${data.kpis.map(item => `<div class="sx-kpi"><div class="label">${esc(item.label)}</div>
            <div class="value">${esc(item.value)}</div><div class="delta ${esc(item.delta.tone)}">${esc(item.delta.text)} ${esc(data.compare)}</div></div>`).join("")}</div>`;
    }

    function chart(data) {
        const busy = data.buckets.some(bucket => bucket.total > 0);
        const bars = data.buckets.map(bucket => bucket.total
            ? `<div class="sx-bar-col" title="${esc(bucket.label)}: ${bucket.positive} positive, ${bucket.neutral} neutral, ${bucket.negative} negative">
                <i class="neg" style="height:${bucket.negative_pct}%"></i><i class="neu" style="height:${bucket.neutral_pct}%"></i><i class="pos" style="height:${bucket.positive_pct}%"></i></div>`
            : `<div class="sx-bar-col" title="${esc(bucket.label)}: no mentions"><i style="height:2px;background:#e3e6ef"></i></div>`).join("");
        return `<section class="sx-card sx-card-pad" aria-label="Sentiment trend" style="flex:999 1 480px;min-width:0">
            <div class="sx-between" style="margin-bottom:14px"><h2 class="sx-title">Sentiment over time</h2>
                <div class="sx-legend"><span><i style="background:#15803D"></i>Positive</span><span><i style="background:#CBD5E1"></i>Neutral</span><span><i style="background:#C2410C"></i>Negative</span></div></div>
            ${busy ? `<div class="sx-bars">${bars}</div>
                <div style="display:flex;gap:10px;margin-top:6px">${data.buckets.map(bucket => `<div style="flex:1;text-align:center;font-size:11px;color:#5B6478">${esc(bucket.label)}</div>`).join("")}</div>`
                : `<div class="sx-empty"><b>No mentions in this period</b>Mentions appear as connected accounts capture comments, messages and tracked keywords.</div>`}
            ${data.spike ? `<div class="sx-alert warn" style="margin-top:12px;font-size:12.5px"><b>Spike detected:</b> ${esc(data.spike.text)}.</div>` : ""}
        </section>`;
    }

    function callouts(data) {
        const items = data.callouts.length ? data.callouts.map(item => `<div class="sx-callout"><div class="sx-between" style="flex-wrap:nowrap;align-items:flex-start">
            <b style="font-size:13px">${esc(item.title)}</b>${`<span class="sx-chip ${TONE[item.tone] || "neu"}">${esc(item.tag)}</span>`}</div>
            <div style="font-size:12.5px;color:#374151;margin-top:4px;line-height:1.45">${esc(item.body)}</div></div>`).join("")
            : `<div class="sx-empty">Call-outs appear once there are mentions to analyse.</div>`;
        return `<section class="sx-card sx-card-pad" aria-label="Top call-outs" style="flex:1 1 320px;max-width:420px;display:flex;flex-direction:column;gap:10px">
            <h2 class="sx-title" style="margin-bottom:4px">Top call-outs</h2>${items}<div class="sx-sub">Generated from keyword and sentiment rules, not an AI model.</div></section>`;
    }

    function comparison(data, editable) {
        const rows = data.comparison.length ? data.comparison.map(item => `<tr>
            <td style="font-weight:${item.own ? 700 : 400}">${esc(item.name)}</td>
            <td><div style="display:flex;align-items:center;gap:8px"><div class="sx-bar" style="width:110px"><span style="width:${item.share_of_voice}%"></span></div>${item.share_of_voice}%</div></td>
            <td style="color:${nsColor(item.net_sentiment)};font-weight:600">${signed(item.net_sentiment)}</td>
            <td class="sx-muted">${esc(item.top_theme || "—")}</td></tr>`).join("")
            : `<tr><td colspan="4"><div class="sx-empty">Add brand and competitor entities in Listening setup to compare share of voice.</div></td></tr>`;
        return `<section class="sx-card sx-card-pad" aria-label="Competitor comparison" style="flex:1 1 420px;min-width:0">
            <div class="sx-between"><h2 class="sx-title">Brand comparison</h2>${editable ? '<a class="sx-sub" href="listening.html">Edit competitor set</a>' : ""}</div>
            <div class="sx-table-scroll"><table class="sx-table" style="margin-top:10px;min-width:420px"><thead><tr><th>Brand</th><th>Share of voice</th><th>Net sentiment</th><th>Top theme</th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
    }

    function cities(data) {
        const tiles = data.cities.length ? data.cities.map(city => {
            const good = (city.net_sentiment ?? 0) >= 0;
            return `<div class="sx-city" style="background:${good ? "#E3F4EC" : "#FDECE4"}"><div><b style="font-size:13px">${esc(city.name)}</b><div style="font-size:11px;color:#374151">${city.mentions} mention${city.mentions === 1 ? "" : "s"}</div></div>
                <b style="color:${good ? "#166534" : "#9A3412"}">${signed(city.net_sentiment)}</b></div>`;
        }).join("") : `<div class="sx-empty" style="grid-column:1/-1"><b>No city data yet</b>Add a customer's city in Customer 360 to see sentiment by city.</div>`;
        return `<section class="sx-card sx-card-pad" aria-label="Region sentiment" style="flex:1 1 420px;min-width:0">
            <div class="sx-between"><h2 class="sx-title">Sentiment by city</h2><span class="sx-sub">From customer profiles</span></div>
            <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:12px">${tiles}</div></section>`;
    }

    function leadership(data) {
        const items = data.leadership_watch.length ? data.leadership_watch.map(item => `<div class="sx-watch"><b>${esc(item.name)}</b>
            <div style="font-size:12.5px;color:#374151">${item.mentions} mention${item.mentions === 1 ? "" : "s"} · net ${signed(item.net_sentiment)}${item.type === "leadership" ? ` · tagged in ${item.negative} complaint${item.negative === 1 ? "" : "s"}` : ""}</div></div>`).join("")
            : `<div class="sx-sub" style="flex:1 1 300px">Track executives and campaign hashtags in Listening setup to see them here.</div>`;
        return `<section class="sx-card sx-card-pad" aria-label="Leadership watch" style="display:flex;flex-wrap:wrap;gap:20px;align-items:center">
            <div style="flex:1 1 220px"><h2 class="sx-title">Leadership watch</h2><div class="sx-sub" style="margin-top:4px">Mentions of tracked executives and hashtags, after the relevance filter removed name-alike noise</div></div>${items}</section>`;
    }

    function render(data, { editable = true } = {}) {
        return kpis(data) +
            `<div class="sx-row">${chart(data)}${callouts(data)}</div>` +
            `<div class="sx-row">${comparison(data, editable)}${cities(data)}</div>` + leadership(data);
    }
    return { render };
})();
