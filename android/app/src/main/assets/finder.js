"use strict";

let rememberedRange;

function showFinder(screen) {
    screen.className = "finder-view";
    const first = field("Start IP or CIDR", "127.0.0.1");
    const last = field("End IP", "127.0.0.1");
    const java = check("Java", true);
    const bedrock = check("Bedrock", true);
    const javaPort = field("Java port", "25565", "number");
    const bedrockPort = field("Bedrock port", "19132", "number");
    const custom = field("Custom port (optional)", "", "number");
    const timeout = field("Timeout (ms)", "1000", "number");
    const parallel = field("Parallel IPs", "12", "number");
    const meter = node("progress");
    const progress = node("span", "", "compact");
    const rows = node("div");
    const pageText = node("span");
    const search = field("Search results");
    const edition = choices("Edition", [["", "All"], ["Java", "Java"], ["Bedrock", "Bedrock"]]);
    const version = field("Version");
    const maxPing = field("Maximum ping (ms)", "", "number");
    const minPlayers = field("Minimum players", "", "number");
    const freeSlots = check("Free slots");
    const favorites = check("Favorites");
    const tag = field("Tag");
    const selected = new Set();
    let active = true;
    let polling = false;
    let paused = false;
    let cursor = [null];
    let sort = null;
    let reverse = true;
    let lastPage;
    let signature = "";

    function applyRange(options) {
        first.input.value = options.first;
        last.input.value = options.last ?? options.first;
        java.input.checked = options.java !== null;
        bedrock.input.checked = options.bedrock !== null;
        javaPort.input.value = options.java ?? 25565;
        bedrockPort.input.value = options.bedrock ?? 19132;
        custom.input.value = options.custom ?? "";
        timeout.input.value = options.timeout;
        parallel.input.value = options.workers;
        last.input.disabled = first.input.value.includes("/");
    }

    if (rememberedRange) applyRange(rememberedRange);
    first.input.addEventListener("input", () => { last.input.disabled = first.input.value.includes("/"); });
    const advanced = node("details");
    advanced.append(node("summary", "Ports and scan settings"), body(fields(javaPort, bedrockPort, custom, timeout, parallel)));
    const filters = node("details");
    filters.append(node("summary", "Filters"), body(fields(edition, version, maxPing, minPlayers, tag), group(freeSlots.label, favorites.label)));

    const start = button("Start scan", async () => {
        rememberedRange = {
            first: first.input.value, last: last.input.value, java: java.input.checked ? javaPort.input.value : null,
            bedrock: bedrock.input.checked ? bedrockPort.input.value : null, custom: custom.input.value || null,
            timeout: timeout.input.value, workers: parallel.input.value,
        };
        meter.max = await request("start", {form: rememberedRange});
        selected.clear();
        paused = false;
        pause.textContent = "Pause";
        resetPage();
    });
    const pause = button("Pause", async () => {
        await request("pause", {value: !paused});
        paused = !paused;
        pause.textContent = paused ? "Resume" : "Pause";
    });
    const stop = button("Stop", () => request("stop"));
    const refresh = button("Refresh", () => request("refresh", {selected: [...selected]}));
    const previous = button("Prev", () => {
        if (cursor.length > 1) cursor.pop();
        render();
    });
    const next = button("Next", () => {
        if (lastPage?.rows?.length) cursor.push(lastPage.rows.at(-1).key);
        render();
    });
    const live = button("Live", () => {
        sort = null;
        reverse = true;
        resetPage();
    });
    const importScan = button("Open scan", async () => {
        const path = await native("chooseFile", "scan");
        if (path) {
            await request("importScan", {selected: path});
            selected.clear();
            resetPage();
        }
    });
    screen.append(
        section("IPv4 range", body(fields(first, last), group(java.label, bedrock.label), advanced,
            group(start, pause, stop, refresh), meter, progress)),
        section("Servers", body(search.label, filters, rows, group(previous, next, live, pageText),
            group(button("Export CSV", async () => save(await request("export", {kind: "csv"}))),
                button("Save scan", async () => save(await request("export", {kind: "scan"}))), importScan,
                button("History", showHistory), button("Saved Java servers", showSavedJava)))),
    );
    for (const control of [search, edition, version, maxPing, minPlayers, freeSlots, favorites, tag]) {
        control.input.addEventListener("input", resetPage);
    }

    function resetPage() {
        cursor = [null];
        signature = "";
        render();
    }

    function sorted(label, name) {
        return button(label, () => {
            reverse = sort === name ? !reverse : false;
            sort = name;
            resetPage();
        });
    }

    async function render() {
        if (!active || polling) return;
        polling = true;
        try {
            const page = await request("page", {form: {
                text: search.input.value, edition: edition.input.value, version: version.input.value,
                max_ping: maxPing.input.value ? Number(maxPing.input.value) : null,
                min_players: minPlayers.input.value ? Number(minPlayers.input.value) : null,
                free_slots: freeSlots.input.checked, favorites: favorites.input.checked, tag: tag.input.value,
                after: cursor.at(-1), sort, reverse,
            }});
            if (!active) return;
            lastPage = page;
            const task = page.progress;
            const checked = task?.checked ?? 0;
            meter.value = Math.min(meter.max, checked);
            progress.textContent = `${task?.outcome || (page.running ? (paused ? "Paused" : "Scanning") : "Ready")} · ${checked.toLocaleString()} checked · ${page.all.toLocaleString()} servers · ${page.seconds}s · ${page.traffic} · RAM ${(AndroidFinder.memoryBytes() / 1048576).toFixed(1)} MiB`;
            if (task?.error) status(task.error);
            if (page.monitor_alerts.length) status(page.monitor_alerts.join(" · "));
            start.disabled = page.running;
            pause.disabled = stop.disabled = !page.running;
            refresh.disabled = page.running || page.all === 0;
            previous.disabled = cursor.length < 2;
            next.disabled = page.rows.length < 128 || cursor.length * 128 >= page.matching;
            pageText.textContent = `${page.matching.toLocaleString()} matches · page ${cursor.length}`;
            const updated = JSON.stringify(page.rows);
            if (updated === signature) return;
            signature = updated;
            const scroll = rows.firstElementChild?.scrollLeft || 0;
            const table = makeTable(
                ["Select", "Icon", sorted("Address", "address"), sorted("Edition", "edition"),
                    "★", sorted("Version", "version"), sorted("Players", "players"), sorted("Ping", "ping"), sorted("Message", "motd")],
                page.rows.map(entry => {
                    const server = entry.server;
                    const include = check("", selected.has(entry.id)).input;
                    include.setAttribute("aria-label", `Select ${entry.address}`);
                    include.addEventListener("change", () => include.checked ? selected.add(entry.id) : selected.delete(entry.id));
                    return [include, icon(server.icon_png, 32, "▧"), button(entry.address, () => details(entry)), server.edition,
                        entry.notes.favorite ? "★" : "", server.version,
                        button(`${server.players_online ?? "—"} / ${server.players_max ?? "—"}`, () => showPlayers(entry)),
                        server.responding ? String(server.ping_ms) : "Offline", server.motd];
                }),
            );
            rows.replaceChildren(table);
            table.scrollLeft = scroll;
        } catch (error) {
            if (active) status(error.message);
        } finally {
            polling = false;
        }
    }

    function details(entry) {
        const notes = field("Note", entry.notes.note);
        const tags = field("Tags", entry.notes.tags);
        const favorite = check("Favorite", entry.notes.favorite);
        const server = entry.server;
        const tools = [
            button("Copy address", () => AndroidFinder.copy(entry.address)),
            button("Players", () => showPlayers(entry)),
            button("Monitor", () => showMonitoring(entry)),
        ];
        if (server.edition === "Bedrock") tools.push(button("Add to Minecraft", async () => native("openBedrock", await request("bedrock", {row: entry.id}))));
        else tools.push(button("Add to Java list", () => showSavedJava([entry.id])));
        tools.push(button("Operator Panel", () => {
            preferredOperatorHost = server.ip;
            setView("Operator Panel", showOperator);
        }));
        dialog(entry.address, body(icon(server.icon_png, 64, "▧"), node("p", server.motd), group(...tools),
            fields(notes, tags), group(favorite.label, button("Save note", async () => {
                await request("note", {row: entry.id, favorite: favorite.input.checked, tags: tags.input.value, note: notes.input.value});
                status("Note saved.");
                resetPage();
            }))));
    }

    async function showHistory() {
        const history = await request("history");
        dialog("Scan History", makeTable(["Time", "Checked", "Found", "Result", "Settings"], history.map(row =>
            [row.started_at, String(row.checked), String(row.found), row.outcome, button("Use", () => {
                applyRange({first: row.options.first, last: row.options.last,
                    java: row.options.java_port, bedrock: row.options.bedrock_port,
                    timeout: row.options.timeout_ms, workers: row.options.workers});
                document.querySelector("dialog[open]").close();
            })])));
    }

    async function showSavedJava(single = []) {
        const table = node("div");
        function draw(entries) {
            table.replaceChildren(makeTable(["Name", "Address", "Packs", "Edit", "Remove"], entries.map(entry => [
                entry.name, entry.address, entry.packs, button("Edit", () => {
                    const name = field("Server name", entry.name);
                    const address = field("Address", entry.address);
                    const edit = dialog("Edit Java server", body(fields(name, address), button("Save", async () => {
                        draw(await request("javaChange", {action: "edit", index: entry.index, name: name.input.value, address: address.input.value}));
                        edit.close();
                    })));
                }),
                button("Remove", async () => draw(await request("javaChange", {action: "remove", index: entry.index}))),
            ])));
        }
        dialog("Saved Java servers", body(group(button("Open servers.dat", async () => {
            const path = await native("chooseFile", "servers");
            if (path) draw(await request("javaList", {selected: path}));
        }), button("Add selected", async () => {
            const targets = single.length ? single : [...selected];
            if (!targets.length) throw new Error("Select at least one Java server.");
            draw(await request("javaChange", {action: "add", rows: targets}));
        }), button("Save servers.dat", async () => save(await request("javaExport")))), table));
        draw(await request("javaList"));
    }

    render();
    const timer = setInterval(render, 900);
    return () => { active = false; clearInterval(timer); };
}

async function showPlayers(entry) {
    const search = field("Search players");
    const port = field("Query port", String(entry.server.port), "number");
    const data = node("div");
    let current = await request("players", {row: entry.id});
    const render = () => {
        const visible = current.players.filter(player => (player.name + player.uuid).toLowerCase().includes(search.input.value.toLowerCase()));
        data.replaceChildren(
            node("p", current.players.length ? `${current.players.length} published out of ${current.total ?? "?"} online · ${current.source}`
                : "Player list unavailable"),
            makeTable(["Name", "UUID"], visible.map(player => [player.name, player.uuid])),
        );
    };
    search.input.addEventListener("input", render);
    const actions = group(button("Refresh", async () => {
        current = await request("players", {row: entry.id, refresh: true});
        render();
    }), button("Copy", () => AndroidFinder.copy(current.players.map(row => [row.name, row.uuid].join("\t")).join("\n"))));
    if (entry.server.edition === "Java") actions.append(port.label, button("Query", async () => {
        current = await request("players", {row: entry.id, query_port: Number(port.input.value)});
        render();
    }));
    dialog("Online Players", body(search.label, actions, data));
    render();
}

async function showMonitoring(entry) {
    const interval = field("Interval (seconds)", "60", "number");
    const offline = check("Offline alert");
    const recovery = check("Recovery alert");
    const room = check("Slot alert");
    const results = node("div");
    const redraw = async mode => {
        const response = await request("monitor", {row: entry.id, mode, interval: Number(interval.input.value),
            offline: offline.input.checked, recovery: recovery.input.checked, room: room.input.checked});
        const s = response.summary;
        results.replaceChildren(node("p", response.status));
        if (!s) return;
        const date = value => value ? new Date(value * 1000).toLocaleString() : "—";
        results.append(makeTable(["First seen", "Last seen", "Last checked", "Average ping", "Peak players"], [
            [date(s.first_seen), date(s.last_seen), date(s.last_checked), s.average_ping?.toFixed(1), s.peak_players],
        ]));
        const checks = response.entries[0];
        for (const [title, key] of [["Recent ping", "ping"], ["Recent players", "players"]]) {
            const values = [...checks].reverse().map(row => row[key]);
            const canvas = node("canvas");
            canvas.width = 480;
            canvas.height = 100;
            drawSeries(canvas, values);
            results.append(section(title, body(canvas)));
        }
        results.append(makeTable(["Downtime from", "Last failed check", "Recovered"], response.entries[1].map(
            row => [date(row.first), date(row.last), date(row.recovered)])));
    };
    results.className = "charts";
    const window = dialog("Monitor server", body(interval.label, group(offline.label, recovery.label, room.label),
        group(button("Start", () => redraw("start")), button("Stop", () => redraw("stop")), button("Refresh", () => redraw("status"))), results));
    await redraw("status");
    const timer = setInterval(run(() => redraw("status")), 3000);
    window.addEventListener("close", () => clearInterval(timer), {once: true});
}

function drawSeries(canvas, values) {
    const ctx = canvas.getContext("2d");
    const high = Math.max(1, ...values.filter(value => value != null));
    ctx.strokeStyle = "#20426b";
    ctx.lineWidth = 2;
    ctx.beginPath();
    let previous = false;
    values.forEach((value, i) => {
        if (value == null) { previous = false; return; }
        const x = 5 + i * (canvas.width - 10) / Math.max(1, values.length - 1);
        const y = canvas.height - 5 - value / high * (canvas.height - 10);
        if (previous) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        previous = true;
    });
    ctx.stroke();
}
