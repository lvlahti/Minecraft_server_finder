"use strict";

async function showPlayerStatus(host, roster, switchServer) {
    const header = node("div");
    const info = node("p", "Choose a player or enter a username or UUID.");
    const state = node("p", "Loading…");
    const result = node("div");
    const controls = node("div");
    const nav = node("div", null, "row");
    const server = node("p", "Server · " + roster.server);
    host.append(body(header, group(server, button("Switch server…", switchServer)), info, controls, state, result, nav));
    const api = (query, extra = {}) => op("player-status", {query, ...extra});
    let capabilities;
    let requestId = 0;
    let waiting = false;
    let queued = false;
    let cursor = [null];
    let offset = 0;
    let identity = null;
    let headerId = null;
    let cutoff = "";
    let getRequest;
    let iconSource = "";
    let liveTimer;
    const comparisonColumns = new Map();
    let detail, sort;
    const name = field("Username or UUID");
    const players = choices("Online players", [["", "Choose player"], ...roster.players.map(p => [p.uuid, p.name])]);
    const queryText = field("Search");
    const loadButton = button("Load", selectPlayer);
    const fresh = button("Refresh", () => { headerId = null; return load(); });
    const previous = button("Prev", () => move(-1));
    const next = button("Next", () => move(1));
    async function init() {
        capabilities = await api({action: "capabilities"});
        if (!host.isConnected) return;
        if (capabilities.status !== "ready") {
            state.textContent = capabilities.states[capabilities.status] || "Not Supported";
            controls.replaceChildren(button("Retry", init));
            return;
        }
        open();
    }

    function open() {
        const period = choices("Period", Object.entries(capabilities.periods).map(([label, code]) => [code, label]), "all");
        const sectionName = choices("Category", Object.keys(capabilities.categories).map(label => [label, label]), "Overview");
        const views = node("div");
        const art = button("Item Icons…", async () => {
            const file = await native("chooseFile", "icons");
            if (file) { iconSource = file; load(); }
        });
        const actions = [loadButton, fresh, art];
        if (capabilities.directory) {
            actions.push(button("Offline Players…", () => playerStatusDirectory(api, capabilities, period.input.value,
                comparisonColumns, uuid => { name.input.value = uuid; selectPlayer(); })),
            button("Compare Players…", () => playerStatusDirectory(api, capabilities, period.input.value, comparisonColumns)));
        }
        controls.replaceChildren(fields(players, name, period, sectionName), group(...actions), views);
        players.input.addEventListener("change", () => {
            if (players.input.value) name.input.value = players.input.options[players.input.selectedIndex].text;
            selectPlayer();
        });
        name.input.addEventListener("keydown", event => { if (event.key === "Enter") loadButton.click(); });
        period.input.addEventListener("change", reset);
        sectionName.input.addEventListener("change", changeCategory);
        const view = choices("View", []);
        view.input.addEventListener("change", changeView);
        changeCategory();

        function changeCategory() {
            const category = capabilities.categories[sectionName.input.value];
            const options = [];
            if (Object.keys(category.metrics).length) options.push(["summary", "Summary"]);
            if (category.breakdowns) options.push(["details", "Breakdown"]);
            if (category.charts) options.push(["series", "Activity chart"]);
            if (category.history.length) options.push(["audit", "History"]);
            if (sectionName.input.value === "Live Status") options.push(["live", "Live"]);
            view.input.replaceChildren(...options.map(([value, label]) => {
                const item = node("option", label);
                item.value = value;
                return item;
            }));
            changeView();
        }

        function changeView() {
            const action = view.input.value;
            const category = capabilities.categories[sectionName.input.value];
            detail = null;
            sort = null;
            if (action === "details") {
                detail = choices("Breakdown", Object.entries(category.breakdowns));
                sort = choices("Sort", [["descending", "Most first"], ["ascending", "Fewest first"], ["name", "Name"]]);
            }
            if (action === "audit") {
                const allowed = category.history.filter(key => (capabilities.auditMetrics || []).includes(key));
                detail = choices("Event type", [["", "All recorded types"], ...allowed.map(key => [key, capabilities.labels[key]])]);
                sort = choices("Sort", [["newest", "Newest"], ["oldest", "Oldest"]]);
            }
            if (action === "series") sort = choices("Group by", [["day", "Daily"], ["week", "Weekly"], ["month", "Monthly"]]);
            for (const field of [detail, sort].filter(Boolean)) field.input.addEventListener("change", reset);
            queryText.input.value = "";
            views.replaceChildren(fields(view, ...[detail, sort].filter(Boolean)));
            if (["details", "audit"].includes(action)) views.append(group(queryText.label, button("Search", reset)));
            reset();
        }

        function request() {
            const category = capabilities.categories[sectionName.input.value];
            const action = view.input.value;
            const player = identity || players.input.value || name.input.value.trim();
            const query = {action, player, period: period.input.value};
            if (action === "summary") query.metrics = Object.keys(category.metrics).filter(key => capabilities.metrics.includes(key));
            if (action === "details") Object.assign(query, {metric: detail.input.value, sort: sort.input.value,
                search: queryText.input.value.trim(), offset});
            if (action === "audit") Object.assign(query, {metrics: detail.input.value ? [detail.input.value] : category.history,
                sort: sort.input.value, search: queryText.input.value.trim(), ...cursor.at(-1)});
            if (action === "series") query.sort = sort.input.value;
            if (action === "live" && player.length !== 36) Object.assign(query, {action: "summary", metrics: []});
            return [query, view.input.value, sectionName.input.value, category.notice];
        }

        getRequest = request;
        reset();
    }

    function selectPlayer() {
        const selected = roster.players.find(p => p.name.toLowerCase() === name.input.value.trim().toLowerCase());
        players.input.value = selected?.uuid || "";
        identity = selected?.uuid || null;
        headerId = null;
        header.replaceChildren();
        info.textContent = "Reading selected player…";
        reset();
    }

    function reset() {
        cursor = [null];
        offset = 0;
        cutoff = "";
        load();
    }

    function move(step) {
        const [, view] = getRequest();
        if (view === "audit") {
            if (step > 0 && cutoff) cursor.push(cutoff);
            else if (step < 0 && cursor.length > 1) cursor.pop();
        } else {
            offset = Math.max(0, offset + step * 30);
        }
        load();
    }

    async function load() {
        clearTimeout(liveTimer);
        if (!getRequest || !host.isConnected) return;
        const id = ++requestId;
        const [query, view, category, notice] = getRequest();
        state.textContent = "Loading…";
        result.replaceChildren();
        nav.replaceChildren();
        if (waiting) { queued = true; return; }
        if (!query.player) { state.textContent = "Choose a player or enter a username or UUID."; return; }
        if (view === "audit" && !capabilities.auditAllowed) {
            state.textContent = "Disabled · An administrator can enable player-status-audit in Bridge.";
            return;
        }
        try {
            waiting = true;
            const data = await api(query, {category, capabilities: {metrics: capabilities.metrics}, auditAllowed: capabilities.auditAllowed});
            if (id !== requestId || !host.isConnected) return;
            const uuid = data.uuid || identity || (/^[a-f0-9-]{36}$/i.test(query.player) ? query.player : null);
            const live = query.action === "live" ? data : uuid && (uuid !== headerId || view === "live")
                ? await api({action: "live", player: uuid}, {auditAllowed: capabilities.auditAllowed}) : null;
            identity = data.uuid || live?.uuid || identity;
            if (id !== requestId || !host.isConnected) return;
            if (live) {
                headerId = identity;
                info.replaceChildren(node("strong", (live.name || data.name || name.input.value) + " · " + (live.online ? "Online" : "Offline")),
                    node("br"), document.createTextNode(identity || ""), node("br"),
                    document.createTextNode([live.world, live.dimension, "afk" in live ? (live.afk ? "AFK" : "Active") : "",
                        live.lastLogin ? "Last login " + formatDate(live.lastLogin) : ""].filter(Boolean).join(" · ")));
                if (live.texture) op("player-status-skin", {texture: live.texture}).then(images => {
                    if (id === requestId && host.isConnected) header.replaceChildren(group(
                        icon(images.avatar, 32, ""), icon(images.skin, 64, "")));
                }).catch(() => {});
            }
            if (data.found === false && (view !== "live" || !live)) {
                state.textContent = data.ambiguous ? "Several players share that name. Enter the UUID." : "No Data · No statistics recorded";
                return;
            }
            const stamp = data.asOf ? "Updated " + formatDate(data.asOf) : "";
            state.textContent = [notice, stamp].filter(Boolean).join(" · ");
            if (view === "summary") result.append(makeTable(["Statistic", "Value"], data.display));
            if (view === "live") {
                if (!live.online) state.textContent = "Offline · " + stamp;
                result.append(makeTable(["Field", "Value"], live.display));
                if (live.online) liveTimer = setTimeout(load, 5000);
            }
            if (view === "details") {
                tableWithArtwork(["Type", "Value"], data.rows.map(row => [row.key, row.display]),
                    query.metric, data.rows.map(row => row.key), id);
                if (!data.rows.length) state.textContent = "No Data · " + stamp;
            }
            if (view === "audit") {
                tableWithArtwork(["Activity", "Date and Time", "Server", "World", "Dimension", "Coordinates", "Details", "Action"],
                    data.events.map(event => {
                        const xyz = [event.x, event.y, event.z].join(", ");
                        return [capabilities.labels[event.metric] || event.metric, formatDate(event.time), data.serverId,
                            event.worldName, event.dimension || "—", xyz, event.detail,
                            button("Copy Coordinates", () => AndroidFinder.copy(xyz))];
                    }), "events", data.events.map(event => event.metric), id);
                if (!data.events.length) state.textContent = (data.disabled ? "Disabled" : "No Data") + " · " + stamp;
            }
            if (view === "series") drawPlayerActivity(result, data.series);
            if (view === "details" || view === "audit") {
                cutoff = data.before == null ? "" : {before: data.before, beforeId: data.beforeId};
                previous.disabled = view === "audit" ? cursor.length <= 1 : offset === 0;
                next.disabled = view === "audit" ? !cutoff : !data.more;
                nav.append(previous, next);
            }
        } catch (error) {
            if (id === requestId && host.isConnected) state.textContent = error.message;
        } finally {
            waiting = false;
            if (queued) { queued = false; load(); }
        }
    }

    function tableWithArtwork(columns, rows, metric, keys, id) {
        const table = makeTable(columns, rows);
        result.append(table);
        if (!keys.length) return;
        op("player-status-icons", {metric, keys, file: iconSource, version: roster.minecraft}).then(images => {
            if (id !== requestId || !table.isConnected || !images.some(Boolean)) return;
            table.querySelector("thead tr").prepend(node("th", "Icon"));
            const body = table.querySelectorAll("tbody tr");
            for (const [index, path] of images.entries()) {
                body[index].insertCell(0).append(icon(path, 24, "—"));
            }
        }).catch(() => {});
    }

    await init();
}

function formatDate(value) {
    return new Date(value).toLocaleString();
}

function drawPlayerActivity(host, series) {
    if (!series.length) { host.append(node("p", "No Data")); return; }
    const canvas = node("canvas");
    canvas.width = 700;
    canvas.height = 190;
    canvas.setAttribute("aria-label", "Playtime by period");
    host.append(body(node("p", "Active time (blue) and AFK time (gray)"), canvas));
    canvas.style.width = "100%";
    const ctx = canvas.getContext("2d");
    const max = Math.max(1, ...series.map(point => point.playtime_ms || 0));
    const step = 665 / series.length;
    series.forEach((point, index) => {
        const active = (point.active_ms || 0) * 145 / max;
        const afk = (point.afk_ms || 0) * 145 / max;
        const x = 20 + step * index;
        ctx.fillStyle = "#20426b";
        ctx.fillRect(x, 160 - active, Math.max(1, step - 3), active);
        ctx.fillStyle = "#879597";
        ctx.fillRect(x, 160 - active - afk, Math.max(1, step - 3), afk);
    });
    const labels = [series[0].date, series.at(-1).date];
    ctx.fillStyle = "#172335";
    ctx.fillText(labels[0], 20, 179);
    if (series.length > 1) ctx.fillText(labels[1], 690 - ctx.measureText(labels[1]).width, 179);
}

function playerStatusDirectory(api, capability, currentPeriod, columns, selectPlayer) {
    const scope = choices("Players", [["all", "All"], ["online", "Online"], ["offline", "Offline"]]);
    const period = choices("Period", Object.entries(capability.periods).map(([label, code]) => [code, label]), currentPeriod);
    const query = field("Name or UUID");
    const content = node("div");
    const state = node("p");
    const results = node("div");
    const pageSize = capability.pageSize;
    const selected = new Map();
    const settings = capability.auditManagement && !selectPlayer;
    const searchable = button("Search", () => load(0));
    const previous = button("Prev", () => load(offset - pageSize));
    const next = button("Next", () => load(offset + pageSize));
    let offset = 0, total = 0, count = 0, busy = false;

    content.append(fields(...(selectPlayer ? [query] : [scope, period, query])), searchable);
    const picker = node("div");
    content.append(picker, results, group(previous, next), state);
    if (settings) content.append(group(button("Delete Selected Logs…", removeLogs),
        button("Log Settings…", editPolicy), button("Clear Selection", () => {
            if (busy) return;
            selected.clear();
            for (const box of results.querySelectorAll("input[type=checkbox]")) box.checked = false;
            pageStatus();
        })));

    const popup = dialog(selectPlayer ? "Offline Players" : "Compare Players", content);
    for (const control of [scope, period]) control.input.addEventListener("change", () => load(0));
    query.input.addEventListener("keydown", event => { if (event.key === "Enter") load(0); });

    if (capability.comparison && !selectPlayer) {
        const category = choices("Category", Object.keys(capability.comparisonOptions).map(key => [key, key]));
        const metric = choices("Statistic", []);
        const detail = field("Specific Minecraft ID (optional)");
        const remove = choices("Visible column", []);
        const setDetails = () => {
            detail.input.value = "";
            detail.input.disabled = !capability.categories[category.input.value]?.breakdowns?.[metric.input.value];
        };
        function setMetrics() {
            metric.input.replaceChildren(...Object.entries(capability.comparisonOptions[category.input.value] || {}).map(([key, label]) => {
                const option = node("option", label);
                option.value = key;
                return option;
            }));
            setDetails();
        }
        function setColumns() {
            remove.input.replaceChildren(...Array.from(columns, ([key, label]) => {
                const option = node("option", label);
                option.value = key;
                return option;
            }));
        }
        category.input.addEventListener("change", setMetrics);
        metric.input.addEventListener("change", setDetails);
        setMetrics();
        setColumns();
        picker.append(fields(category, metric, detail), group(button("Add Column", () => {
            if (busy || !metric.input.value) return;
            const id = detail.input.disabled ? "" : detail.input.value.trim().toLowerCase();
            if (id && !/^[a-z0-9_.:-]{1,64}$/.test(id)) {
                state.textContent = "Use a Minecraft ID such as iron_ore or stone.";
                return;
            }
            const key = metric.input.value + (id ? ":" + id.replace(/^minecraft:/, "") : "");
            if (!columns.has(key) && columns.size >= capability.comparisonLimit) {
                state.textContent = "Remove a column before adding more.";
                return;
            }
            columns.set(key, metric.input.selectedOptions[0].text + (id ? " / " + id : ""));
            setColumns();
            return load(offset);
        }), remove.label, button("Remove Column", () => {
            if (busy) return;
            columns.delete(remove.input.value);
            setColumns();
            return load(offset);
        })));
    }

    function pageStatus() {
        state.textContent = (total ? offset + 1 : 0) + "–" + (offset + count) + " / " + total
            + (settings ? " · " + selected.size + " selected" : "")
            + (!capability.comparison && !selectPlayer ? " · Update lvl_PlayerStatus to compare statistics." : "");
    }

    async function run(payload, onResult) {
        if (busy) return;
        busy = true;
        state.textContent = "Loading…";
        try {
            const data = await api(payload);
            if (popup.isConnected) onResult(data);
        } catch (error) {
            state.textContent = error.message || String(error);
        } finally {
            busy = false;
            previous.disabled = offset === 0;
            next.disabled = offset + pageSize >= total;
        }
    }

    function load(target) {
        const keys = !selectPlayer && capability.comparison ? [...columns.keys()] : [];
        const payload = {action: keys.length ? "compare" : "directory", scope: selectPlayer ? "offline" : scope.input.value,
            query: query.input.value.trim().slice(0, 100), offset: target};
        if (keys.length) Object.assign(payload, {period: period.input.value, metrics: keys});
        return run(payload, data => {
            ({offset, total} = data);
            count = data.players.length;
            const rows = data.players.map((player, index) => {
                const display = data.display?.[index] || [player.name || player.uuid, player.online ? "Online" : "Offline"];
                if (selectPlayer) display[0] = button(display[0], () => { popup.close(); selectPlayer(player.uuid); });
                if (settings) {
                    const box = check("Select " + display[0], selected.has(player.uuid));
                    box.input.setAttribute("aria-label", "Select " + display[0]);
                    box.input.addEventListener("change", () => {
                        if (box.input.checked) selected.set(player.uuid, display[0]);
                        else selected.delete(player.uuid);
                        if (!busy) pageStatus();
                    });
                    display.unshift(box.input);
                }
                return display;
            });
            results.replaceChildren(makeTable([...(settings ? ["Select"] : []), "Player", "Status",
                ...keys.map(key => columns.get(key))], rows));
            pageStatus();
        });
    }

    function removeLogs() {
        if (busy) return;
        if (!selected.size || selected.size > pageSize) {
            state.textContent = "Select between 1 and " + pageSize + " players first.";
            return;
        }
        if (!confirmTwice("Delete all recorded audit events for " + [...selected.values()].join(", ") + "? Player statistics will be kept.")) return;
        return run({action: "audit-delete", players: [...selected.keys()]},
            data => { state.textContent = "Deleted " + data.deleted + " audit events."; });
    }

    function editPolicy() {
        return run({action: "audit-policy"}, data => {
            pageStatus();
            const interval = field("Run cleanup every (days)", data.intervalDays, "number");
            const retention = field("Keep recent logs (days)", data.retentionDays, "number");
            const keep = field("Keep recent logs in this cleanup (days)", data.retentionDays, "number");
            const message = node("p", data.lastCleanup ? "Last automatic cleanup · " + formatDate(data.lastCleanup) : "");
            const settingsDialog = dialog("PlayerStatus Log Settings", body(fields(interval, retention),
                button("Save Schedule", () => submit("audit-config", {intervalDays: interval, retentionDays: retention})),
                fields(keep), button("Clean Up Now…", () => submit("audit-prune", {keepDays: keep})), message));
            function submit(action, entries) {
                const request = {action};
                for (const [key, input] of Object.entries(entries)) {
                    const value = Number(input.input.value);
                    if (!Number.isInteger(value) || value < 1 || value > 36500) {
                        message.textContent = "Enter a whole number from 1 to 36,500.";
                        return;
                    }
                    request[key] = value;
                }
                if (action === "audit-prune" && !confirmTwice("Delete audit events older than " + request.keepDays + " days for all players?")) return;
                settingsDialog.close();
                return run(request, result => {
                    state.textContent = action === "audit-prune" ? "Deleted " + result.deleted + " audit events." : "Saved automatic cleanup settings.";
                });
            }
        });
    }
    return load(0);
}
