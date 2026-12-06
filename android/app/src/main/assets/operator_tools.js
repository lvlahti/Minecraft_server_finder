"use strict";

const MC_COLORS = ["000000","0000aa","00aa00","00aaaa","aa0000","aa00aa","ffaa00","aaaaaa",
    "555555","5555ff","55ff55","55ffff","ff5555","ff55ff","ffff55","ffffff"];
const MC_CODE = "0123456789abcdef";
const WEEK = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"];
const FULL_DAY = "00:00-24:00";

function formatRuns(parent, value) {
    let style = {};
    for (const segment of String(value || "").split(/(§[0-9a-fk-or])/gi)) {
        if (segment.startsWith("§") && segment.length === 2) {
            const code = segment[1].toLowerCase();
            if (code === "r") style = {};
            else if (MC_CODE.includes(code)) style = {color: "#" + MC_COLORS[MC_CODE.indexOf(code)]};
            else if (code === "l") style.fontWeight = "bold";
            else if (code === "o") style.fontStyle = "italic";
            else if (code === "n" || code === "m") style.textDecoration = (style.textDecoration || "") + (code === "n" ? " underline" : " line-through");
            continue;
        }
        if (segment) {
            const span = node("span", segment);
            Object.assign(span.style, style);
            parent.append(span);
        }
    }
}

function richEditor(initial = "", title = "Reason", limit = 200) {
    const entry = node("div", null, "rich-input");
    entry.contentEditable = "true";
    entry.setAttribute("role", "textbox");
    entry.setAttribute("aria-label", title);
    formatRuns(entry, initial);
    const colors = node("div", null, "swatches");
    const apply = (caption, cmd, arg) => {
        const chip = button(caption, () => document.execCommand(cmd, false, arg));
        chip.addEventListener("pointerdown", event => event.preventDefault());
        return chip;
    };
    for (const code of MC_COLORS) {
        const chip = apply(" ", "foreColor", "#" + code);
        chip.className = "swatch";
        chip.style.background = "#" + code;
        chip.setAttribute("aria-label", "Color #" + code);
        colors.append(chip);
    }
    entry.addEventListener("paste", event => {
        event.preventDefault();
        document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
    });
    function read() {
        const parts = [];
        function visit(element, style) {
            if (element.nodeType === Node.TEXT_NODE) { parts.push([element.textContent, style]); return; }
            if (!(element instanceof HTMLElement)) return;
            if (element.tagName === "BR") { parts.push(["\n", style]); return; }
            if (element !== entry && ["DIV", "P"].includes(element.tagName) && parts.length) parts.push(["\n", style]);
            const updated = {...style};
            const color = element.style.color || element.getAttribute("color");
            if (color) {
                const rgb = color.match(/\d+/g);
                const hex = color.startsWith("#") ? color.slice(1).toLowerCase() : rgb?.slice(0, 3).map(n => Number(n).toString(16).padStart(2, "0")).join("");
                if (MC_COLORS.includes(hex)) updated.color = MC_CODE[MC_COLORS.indexOf(hex)];
            }
            if (["B", "STRONG"].includes(element.tagName) || element.style.fontWeight === "bold") updated.l = true;
            if (["I", "EM"].includes(element.tagName) || element.style.fontStyle === "italic") updated.o = true;
            if (element.tagName === "U" || element.style.textDecoration.includes("underline")) updated.n = true;
            if (["S", "STRIKE"].includes(element.tagName) || element.style.textDecoration.includes("line-through")) updated.m = true;
            for (const child of element.childNodes) visit(child, updated);
        }
        visit(entry, {});
        let active = "", encoded = "";
        for (const [text, style] of parts) {
            const selected = (style.color || "") + ["l", "o", "n", "m"].filter(code => style[code]).join("");
            if (selected !== active) {
                if (active && !style.color) encoded += "§r";
                for (const code of selected) encoded += "§" + code;
                active = selected;
            }
            encoded += text;
        }
        encoded = encoded.replace(/\n+$/, "");
        if (encoded.length > limit) throw new Error("Shorten the text or use fewer formatting changes.");
        return encoded;
    }
    return {read, controls: body(node("p", title), entry, colors, group(
        apply("Bold", "bold"), apply("Italic", "italic"), apply("Underline", "underline"),
        apply("Strike", "strikeThrough"), apply("Reset style", "removeFormat")))};
}

function confirmTwice(question) {
    return confirm(question) && confirm("Apply this change now?");
}

function remainingLabel(player) {
    const ms = player.remaining_millis;
    if (ms === -1) return "Unlimited";
    if (typeof ms !== "number") return "—";
    const seconds = Math.ceil(ms / 1000);
    return Math.floor(seconds / 60) + "m " + String(seconds % 60).padStart(2, "0") + "s";
}

async function profileEditor(update) {
    const current = await op("profile", {action: "profile-read"});
    const rich = richEditor(current.motd, "Server description (MOTD)", 512);
    let image = current.icon;
    const preview = node("div");
    const redraw = () => preview.replaceChildren(icon(image, 64, "No icon"));
    redraw();
    const tools = group(preview, button("Choose 64 × 64 PNG", async () => {
        const file = await native("chooseFile", "png");
        if (file) { image = await request("profileIcon", {file}); redraw(); }
    }), button("Remove icon", () => { image = ""; redraw(); }));
    const modal = dialog("Edit Profile", body(rich.controls, tools, button("Save & Apply", async () => {
        const motd = rich.read();
        if (motd.split("\n").length > 2) throw new Error("Use up to two lines.");
        update(await op("profile", {action: "profile-save", revision: current.revision, motd, icon: image}));
        modal.close();
    })));
}

async function moderationDialog(action, player, send) {
    const rich = richEditor();
    const timed = check("Timed ban");
    const minutes = field("Minutes", "60", "number");
    const modal = dialog(action === "ban" ? "Ban player" : "Kick player", body(rich.controls,
        ...(action === "ban" ? [timed.label, minutes.label] : []), button("Apply", async () => {
            const options = {reason: rich.read()};
            if (action === "ban" && timed.input.checked) {
                const count = Number(minutes.input.value);
                if (!Number.isInteger(count) || count <= 0) throw new Error("Enter whole positive minutes.");
                options.minutes = count;
            }
            await send(options);
            modal.close();
        })));
}

function timeRanges(title, existing, exception, apply) {
    let ranges = existing.filter(x => x !== FULL_DAY);
    const allDay = check("Open all day", existing.includes(FULL_DAY));
    const first = field("From", "13:00", "time");
    const last = field("To", "20:00", "time");
    const list = node("div");
    const redraw = () => {
        list.replaceChildren(...(allDay.input.checked ? [node("p", "All day")] : ranges.map(span =>
            group(node("span", span), button("Remove", () => { ranges = ranges.filter(item => item !== span); redraw(); })))));
        first.input.disabled = last.input.disabled = allDay.input.checked;
    };
    const modal = dialog(title, body(allDay.label, fields(first, last), group(button("Add range", () => {
        const start = first.input.value, end = last.input.value === "00:00" ? "24:00" : last.input.value;
        if (allDay.input.checked || !start || !end || start === end) throw new Error("Select different start and end times.");
        if (exception && end < start) throw new Error("Split an overnight exception across the two dates.");
        ranges = [...new Set([...ranges, start + "-" + end])].sort();
        redraw();
    }), button("Apply hours", () => {
        if (!exception && !allDay.input.checked && !ranges.length) throw new Error("Set hours or choose Open all day.");
        apply(allDay.input.checked ? [FULL_DAY] : ranges);
        modal.close();
    })), list));
    allDay.input.addEventListener("change", redraw);
    redraw();
}

function quotaForm(fieldsData) {
    const quota = field("Initial minutes", fieldsData["default-time"], "number");
    const warning = field("Warning minutes (comma separated)", fieldsData["warning-minutes"].join(", "));
    const mode = choices("Refill", ["manual", "daily", "weekly"].map(x => [x, x]), fieldsData["refill.mode"]);
    const day = choices("Refill weekday", WEEK.map(x => [x, x]), fieldsData["refill.day"]);
    const time = field("Refill time", fieldsData["refill.time"], "time");
    const amount = field("Refill minutes", fieldsData["refill.minutes"], "number");
    const checkUpdates = check("Check for updates at startup", fieldsData["check-updates"]);
    const everyone = check("Unlimited for everyone", fieldsData["unlimited-for-all"]);
    const name = field("Minecraft username");
    const exempt = new Map((fieldsData["exempt-players"] || []).map(x => [x.toLowerCase(), x]));
    const exemptRows = node("div");
    function renderExempt() {
        exemptRows.replaceChildren(makeTable(["Exempt players", "Action"], [...exempt].map(([key, username]) =>
            [username, button("Remove", () => { exempt.delete(key); renderExempt(); })])));
    }
    const access = section("Exempt players", body(node("p", "These players have unlimited playtime and can join outside scheduled hours."),
        group(name.label, button("Add", () => {
            const username = name.input.value.trim();
            if (!/^[a-zA-Z0-9_]{1,16}$/.test(username)) throw new Error("Enter a valid Minecraft username.");
            const key = username.toLowerCase();
            if (exempt.has(key)) throw new Error("This player is already on the list.");
            exempt.set(key, username);
            name.input.value = "";
            renderExempt();
        })), exemptRows));
    renderExempt();
    const modern = "unlimited-for-all" in fieldsData;
    return {view: body(fields(quota, warning, mode, day, time, amount), checkUpdates.label,
        ...(modern ? [everyone.label, access] : [])), read: () => {
        const warnings = warning.input.value.split(",").map(x => x.trim()).filter(Boolean).map(Number);
        const values = [quota, amount].map(x => Number(x.input.value));
        if (values.some(n => !Number.isSafeInteger(n) || n < 0) || warnings.some(n => !Number.isSafeInteger(n) || n <= 0)) {
            throw new Error("Enter valid whole minutes.");
        }
        return {"default-time": values[0], "warning-minutes": warnings, "check-updates": checkUpdates.input.checked,
            "refill.mode": mode.input.value, "refill.day": day.input.value, "refill.time": time.input.value, "refill.minutes": values[1],
            ...(modern ? {"unlimited-for-all": everyone.input.checked,
                "exempt-players": [...exempt.values()]} : {})};
    }};
}

function scheduleForm(data) {
    const enabled = check("Restrict entry by schedule", data.enabled);
    const timezone = field("Time zone", data.timezone);
    const days = Object.fromEntries(WEEK.map(day => [day, data.days[day] || data.days[day.toLowerCase()] || []]));
    const exceptions = {...data.exceptions};
    const weekly = node("div"), dated = node("div");
    const active = {};
    for (const day of WEEK) {
        const allow = active[day] = check(day, days[day].length > 0);
        const summary = node("span");
        const show = () => summary.textContent = allow.input.checked ? (days[day].length ? days[day].join(" · ") : "All day") : "Closed";
        const edit = button("Hours…", () => timeRanges(day, days[day].length ? days[day] : [FULL_DAY], false, value => {
            days[day] = value; allow.input.checked = true; show();
        }));
        const row = node("div", null, "day-row");
        row.append(allow.label, edit, summary);
        allow.input.addEventListener("change", show);
        show();
        weekly.append(row);
    }
    function showDates() {
        dated.replaceChildren(...Object.entries(exceptions).sort().map(([date, spans]) => group(
            node("span", date + " · " + (spans.join(", ") || "Closed")),
            button("Edit", () => timeRanges(date, spans, true, value => { exceptions[date] = value; showDates(); })),
            button("Remove", () => { delete exceptions[date]; showDates(); }))));
    }
    function addDate() {
        const cal = choices("Calendar", [["gregorian", "Gregorian"], ["jalali", "Solar Hijri (Shamsi)"]]);
        const day = field("Date (YYYY-MM-DD or YYYY/MM/DD)");
        const modal = dialog("Add date exception", body(fields(cal, day), button("Choose hours", async () => {
            const iso = await request("calendarDate", {value: day.input.value, jalali: cal.input.value === "jalali"});
            modal.close();
            timeRanges(iso, exceptions[iso] || [], true, value => { exceptions[iso] = value; showDates(); });
        })));
    }
    showDates();
    return {view: body(group(enabled.label, timezone.label), section("Weekly hours", weekly),
        section("Date exceptions", body(dated, button("Add date…", addDate)))), read: () => ({
        enabled: enabled.input.checked, timezone: timezone.input.value.trim(), exceptions,
        days: Object.fromEntries(WEEK.map(day => [day, !active[day].input.checked ? [] : days[day].length ? days[day] : [FULL_DAY]]))
    })};
}

function messageForm(fieldsData) {
    const values = {...fieldsData};
    const key = choices("Message", Object.keys(values).map(x => [x, x]));
    const entry = node("textarea");
    entry.rows = 5;
    let previous = key.input.value;
    entry.value = values[previous] || "";
    function remember() { values[previous] = entry.value; }
    key.input.addEventListener("change", () => { remember(); previous = key.input.value; entry.value = values[previous] || ""; });
    return {view: body(key.label, entry, node("p", "Minecraft codes such as &a and placeholders such as {minutes} are supported.")),
        read: () => { remember(); return values; }};
}

async function timeLimitPanel(host, roster) {
    const quota = node("div"), balances = node("div");
    let requested = 0, saveButton, readForm, revision, opened, baseline;
    const statusLine = node("p");
    const forms = {"config.yml": quotaForm, "schedule.yml": scheduleForm, "messages.yml": messageForm};
    function summary(reply) {
        statusLine.textContent = (reply.open ? "Server open" : "Server closed") +
            (reply.nextOpening ? " · Opens " + reply.nextOpening : "") + (reply.nextRefill ? " · Refill " + reply.nextRefill : "");
    }
    function changed() {
        if (!readForm) return {};
        return Object.fromEntries(Object.entries(readForm()).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(baseline[key])));
    }
    async function load(file, ask = true) {
        if (ask && Object.keys(changed()).length && !confirm("Discard unsaved TimeLimit changes?")) return;
        const serial = ++requested;
        const reply = await op("timelimit", {action: "timelimit-read", file});
        if (serial !== requested || !host.isConnected) return;
        if (!reply.fields) throw new Error("Install TimeLimit 1.3.0 or newer.");
        const form = forms[file](reply.fields);
        readForm = form.read;
        baseline = structuredClone(readForm());
        revision = reply.revision;
        opened = file;
        quota.replaceChildren(form.view);
        saveButton.disabled = false;
        summary(reply);
    }
    saveButton = button("Save & Apply", async () => {
        const newFields = changed();
        if (!Object.keys(newFields).length) return;
        const reply = await op("timelimit", {action: "timelimit-save", file: opened, revision, fields: newFields});
        baseline = structuredClone(readForm());
        revision = reply.revision;
        summary(reply);
        status("TimeLimit settings saved.");
    });
    saveButton.disabled = true;
    const target = choices("Players", [["all", "All"], ["online", "Online"], ["offline", "Offline"]]);
    const operation = choices("Operation", ["View", "Set", "Add", "Remove", "Reset", "Unlimited", "Limited", "Exempt", "Unexempt"].map(x => [x.toLowerCase(), x]));
    const minutes = field("Minutes", "", "number");
    const names = new Map();
    const result = node("p");
    async function players() {
        const old = target.input.value;
        const updates = new Map(roster.players.map(p => [p.uuid, p.name]));
        if (roster.offline_players) {
            let offset = 0, total = Infinity;
            while (offset < total && host.isConnected) {
                const page = await op("offline", {offset, query: ""});
                for (const p of page.players) if (p.name) updates.set(p.uuid, p.name);
                total = Math.min(total, page.total);
                offset += 40;
            }
        }
        target.input.replaceChildren(...["All", "Online", "Offline"].map(label => {
            const item = node("option", label); item.value = label.toLowerCase(); return item;
        }));
        const counts = new Map();
        for (const name of updates.values()) counts.set(name.toLowerCase(), (counts.get(name.toLowerCase()) || 0) + 1);
        names.clear();
        for (const [id, name] of [...updates].sort((a, b) => a[1].localeCompare(b[1]))) {
            const label = counts.get(name.toLowerCase()) > 1 || ["all", "online", "offline"].includes(name.toLowerCase()) ? name + " (" + id + ")" : name;
            const item = node("option", label);
            item.value = id;
            target.input.append(item);
            names.set(id, name);
        }
        target.input.value = [...target.input.options].some(x => x.value === old) ? old : "all";
    }
    balances.append(fields(target, operation, minutes), group(button("Reload players", players), button("Apply", async () => {
        const action = operation.input.value, key = target.input.value, username = names.get(key);
        if (!username && ["view", "exempt", "unexempt"].includes(action)) throw new Error("Choose an individual player.");
        if (action === "reset" && !username && !confirmTwice("Reset this group's balances?")) return;
        const data = {action: "timelimit-balance", operation: action === "view" ? "left" : action,
            target: ["exempt", "unexempt"].includes(action) ? username : key};
        if (["set", "add", "remove"].includes(action)) {
            if (!/^\d{1,15}$/.test(minutes.input.value)) throw new Error("Enter whole non-negative minutes.");
            data.minutes = minutes.input.value;
        }
        const reply = await op("timelimit", data);
        result.textContent = "remainingMillis" in reply ? remainingLabel({remaining_millis: reply.remainingMillis}) : "Saved.";
        if (opened === "config.yml" && ["exempt", "unexempt", "unlimited", "limited"].includes(action) && !Object.keys(changed()).length) {
            await load(opened, false);
        }
    })), result);
    host.replaceChildren(section("TimeLimit", body(group(button("Quota & refill", () => load("config.yml")),
        button("Weekly hours & dates", () => load("schedule.yml")), button("Messages", () => load("messages.yml")),
        saveButton), statusLine, quota)), section("Player balance", body(balances)));
    await load("config.yml");
    await players();
}

function timedPlayerAction(title, unit, submit) {
    const value = field(unit, "10", "number");
    const modal = dialog(title, body(value.label, button("Apply", async () => {
        const number = Number(value.input.value);
        if (!Number.isSafeInteger(number) || number <= 0) throw new Error("Enter a positive whole number.");
        await submit(number);
        modal.close();
    })));
}

function renderPluginTabs(host, roster, switchServer) {
    const links = group();
    const inner = node("div");
    host.replaceChildren(links, inner);
    let generation = 0;
    const options = [];
    if (roster.time_limit_admin) options.push(["TimeLimit", view => timeLimitPanel(view, roster)]);
    if (roster.plugin_controls && roster.plugins.some(([name]) => name === "AuthMe")) {
        options.push(["AuthMe", view => pluginSettings(view, "authMe", roster)]);
    }
    if (roster.essentials) options.push(["EssentialsX", view => pluginSettings(view, "essentials", roster)]);
    if (roster.luckperms_admin) options.push(["LuckPerms", view => luckPermsPanel(view)]);
    if (roster.player_status) options.push(["PlayerStatus", view => showPlayerStatus(view, roster, switchServer)]);
    const open = ([name, mount]) => {
        const current = ++generation;
        for (const item of links.children) item.classList.toggle("active", item.textContent === name);
        const view = node("div");
        inner.replaceChildren(view);
        return Promise.resolve(mount(view)).catch(error => {
            if (generation === current) view.textContent = error.message;
        });
    };
    for (const pair of options) links.append(button(pair[0], () => open(pair)));
    if (options.length) open(options[0]);
    else inner.textContent = "No supported plugin controls are enabled on this server.";
}

async function pluginSettings(host, name, roster) {
    const overview = await op("plugin", {action: "overview"});
    const config = overview[name];
    const box = node("div");
    if (config) {
        const labels = {
            minPassword: "Minimum password length", maxPassword: "Maximum password length",
            registrationsPerIp: "Registrations per IP", registrationEnabled: "Allow registration",
            loginTimeout: "Login timeout (seconds)", registerTimeout: "Registration timeout (seconds)",
            jailOnlineTime: "Count jail time while online", teleportDelay: "Teleport delay (seconds)",
            jailRelease: "Jail release destination",
        };
        const controls = Object.entries(config).filter(([key]) => key in labels).map(([key, value]) => [key,
            key === "jailRelease" ? choices(labels[key], [["back","Previous location"],["spawn","Spawn"],["off","Stay in place"]], value)
                : typeof value === "boolean" ? check(labels[key], value) : field(labels[key], value, "number"), value]);
        box.append(section(name === "authMe" ? "Registration and login" : "Jail and teleport", body(
            fields(...controls.map(([, control]) => control)), button("Apply Settings", async () => {
                const values = Object.fromEntries(controls.map(([key, control, old]) => [key,
                    typeof old === "boolean" ? control.input.checked : typeof old === "number" ? Number(control.input.value) : control.input.value]));
                await op("plugin", {action: name === "authMe" ? "authme-settings" : "essentials-settings", ...values});
                status("Settings saved.");
            }))));
    }
    host.replaceChildren(box);
    if (name === "authMe" && overview.authMeAccounts) await authAccounts(box, roster);
    if (name === "essentials") {
        box.append(group(button("Warps & Jails…", () => essentialLocations(roster)),
            ...(roster.jail_admin ? [button("Jailed players…", jailedPlayers)] : []),
            ...(roster.entity_controls ? [button("World entities…", () => worldEntities(roster))] : [])));
    }
}

async function authAccounts(host, roster) {
    let offset = 0;
    const query = field("Find registered accounts");
    const results = node("div");
    async function read() {
        const data = await op("plugin", {action: "authme-accounts", offset, query: query.input.value});
        offset = data.offset;
        const previous = button("Prev", () => { offset -= 40; return read(); });
        const next = button("Next", () => { offset += 40; return read(); });
        previous.disabled = offset === 0;
        next.disabled = offset + 40 >= data.total;
        results.replaceChildren(makeTable(["Account", "UUID", "Actions"], data.accounts.map(p => [
            p.name, p.uuid, group(button("Unregister", async () => {
                if (!confirm("Unregister " + p.name + "?")) return;
                await op("plugin", {action: "unregister-account", name: p.name});
                await read();
            }), ...(p.uuid && roster.moderation ? [button("Ban…", () => moderationDialog("ban", p, async options => {
                await op("plugin", {action: "ban-account", uuid: p.uuid, name: p.name, ...options});
                await read();
            }))] : []))])), group(previous, next, node("span", data.total + " accounts")));
    }
    host.append(section("Registered accounts", body(group(query.label, button("Search", () => { offset = 0; return read(); })), results)));
    await read();
}

function locationFields(roster, initial = {}) {
    const world = choices("World", roster.worlds.map(entry => [entry.uuid, entry.name]), initial.world);
    const point = ["X", "Y", "Z"].map(axis => field(axis, initial[axis.toLowerCase()] ?? "", "number"));
    for (const input of point) input.input.step = "any";
    function read() {
        if (!world.input.value || point.some(p => !p.input.value || !Number.isFinite(Number(p.input.value)))) {
            throw new Error("Choose a world and enter valid X, Y, and Z coordinates.");
        }
        const [x, y, z] = point.map(p => Number(p.input.value));
        return {world: world.input.value, x, y, z};
    }
    return {controls: fields(world, ...point), read};
}

function renderHealth(host, active) {
    const metrics = node("div");
    const recent = node("div");
    const note = node("p", "Reading server health…");
    const refresh = button("Refresh", read);
    const panel = section("Server health", body(metrics, group(refresh, note), recent));
    host.replaceChildren(panel);
    let pending = false;
    let timer;
    async function read() {
        clearTimeout(timer);
        if (pending || !active() || !panel.isConnected) return;
        pending = true;
        refresh.disabled = true;
        try {
            const data = await op("health");
            if (!active() || !panel.isConnected) return;
            const tps = data.tps.map(value => value.toFixed(2)).join(" / ");
            const size = (value, units) => (value / (units === "GiB" ? 1073741824 : 1048576)).toFixed(1) + " " + units;
            metrics.replaceChildren(makeTable(["Measurement", "Value"], [
                ["TPS (1 / 5 / 15 min)", tps || "Unavailable"],
                ["Average tick time", data.mspt == null ? "Unavailable" : data.mspt.toFixed(2) + " ms"],
                ["Java heap", size(data.heapUsed, "MiB") + " / " + size(data.heapMax, "MiB")],
                ["World disk", data.diskAvailable == null || data.diskTotal == null ? "Unavailable"
                    : size(data.diskAvailable, "GiB") + " free / " + size(data.diskTotal, "GiB")],
            ]));
            const events = data.pluginEvents;
            recent.replaceChildren(section("Recent plugin warnings and errors", events?.length ?
                makeTable(["Server time", "Level", "Plugin"], events.map(event => [event.time, event.level, event.plugin])) :
                body(node("p", events ? "No plugin warnings or errors in the latest log excerpt." : "Plugin log unavailable."))));
            note.textContent = "Updated " + data.serverTime;
        } catch (error) {
            if (active() && panel.isConnected) note.textContent = error.message;
        } finally {
            pending = false;
            refresh.disabled = false;
            if (active() && panel.isConnected) timer = setTimeout(read, 5000);
        }
    }
    read();
}

async function loginTeleportView(roster) {
    let data = await op("login-teleport", {action: "login-teleport-read"});
    const labels = {last: "Last position", home: "Home", custom: "Custom coordinates", warp: "Warp", inherit: "Use server default"};
    const known = choices("Choose player", []);
    const name = field("Or type a Minecraft username");
    const controls = node("div");
    const note = node("p", data.authMeWarning
        ? "AuthMe login event unavailable. Only players already authenticated on join can be moved." : "");
    const saveStatus = node("p");
    const keys = () => [...new Set([...Object.keys(data.rules), ...roster.players.map(player => player.name.toLowerCase())])]
        .filter(key => key !== "*").sort();

    function updatePlayers(selection) {
        known.input.replaceChildren(...[["*", "Server default"], ...keys().map(key => [key, key])]
            .map(([value, label]) => {
                const option = node("option", label);
                option.value = value;
                return option;
            }));
        known.input.value = selection;
    }

    function load() {
        const key = name.input.value.trim().toLowerCase() || known.input.value;
        const rule = Object.hasOwn(data.rules, key) ? data.rules[key] : {};
        const warps = (data.warps || []).map(warp => [warp.name, warp.name]);
        const current = rule.mode || (key === "*" ? "last" : "inherit");
        const available = ["last", "custom", ...(data.essentials ? ["home"] : []),
            ...(warps.length ? ["warp"] : []), ...(key === "*" ? [] : ["inherit"])];
        const mode = choices("Destination", [...new Set([...available, current])].map(code => [code, labels[code]]), current);
        const warp = choices("Warp", warps, rule.warp);
        const point = locationFields(roster, rule);
        const save = button("Save", async () => {
            if (key !== "*" && !/^[a-z0-9_]{1,16}$/.test(key)) throw new Error("Enter a valid Minecraft username.");
            const value = mode.input.value;
            const extra = value === "custom" ? point.read() : value === "warp" ? {warp: warp.input.value} : {};
            save.disabled = true;
            try {
                data = await op("login-teleport", {action: "login-teleport-write", target: key, mode: value, ...extra});
                updatePlayers(Object.hasOwn(data.rules, key) ? key : "*");
                name.input.value = "";
                saveStatus.textContent = "Saved.";
                load();
            } finally {
                save.disabled = false;
            }
        });
        const update = () => {
            warp.label.hidden = mode.input.value !== "warp";
            point.controls.hidden = mode.input.value !== "custom";
        };
        mode.input.addEventListener("change", update);
        controls.replaceChildren(mode.label, warp.label, point.controls, save);
        update();
    }
    known.input.addEventListener("change", () => { name.input.value = ""; saveStatus.textContent = ""; load(); });
    name.input.addEventListener("input", () => { saveStatus.textContent = ""; load(); });
    updatePlayers("*");
    load();
    dialog("Teleport after login", body(fields(known, name), controls, note, saveStatus));
}

async function dimensionsView() {
    let data = await op("dimensions", {action: "dimension-read"});
    const world = choices("Destination", data.worlds.map(row => [row.uuid, row.name + " · " + row.dimension]));
    const settings = node("div");
    const note = node("p");
    let saving = false;
    async function send(change) {
        if (saving) return;
        saving = true;
        world.input.disabled = true;
        try {
            data = await op("dimensions", {action: "dimension-write", world: world.input.value, ...change});
            note.textContent = "Saved.";
        } finally {
            saving = false;
            world.input.disabled = false;
            draw();
        }
    }

    function draw() {
        const row = data.worlds.find(item => item.uuid === world.input.value);
        if (!row) { settings.textContent = "No loaded dimensions."; return; }
        const allowed = check("Allow everyone to enter", row.allowed);
        allowed.input.addEventListener("change", run(() => send({setting: "allowed", value: allowed.input.checked})));
        const person = field("Minecraft username or UUID");
        const groupName = choices("LuckPerms group", data.availableGroups.map(value => [value, value]));
        const addGroup = button("Add group", () => send({setting: "add", kind: "group", value: groupName.input.value}));
        addGroup.disabled = !data.availableGroups.length;
        const rows = kind => row[kind + "s"].map(value => [value,
            button("Remove", () => send({setting: "remove", kind, value}))]);
        settings.replaceChildren(allowed.label,
            node("p", "When unchecked, only listed players and LuckPerms groups can enter."),
            group(person.label, button("Add player", () => {
                if (!person.input.value.trim()) throw new Error("Enter a Minecraft username or UUID.");
                return send({setting: "add", kind: "player", value: person.input.value.trim()});
            })),
            makeTable(["Allowed player", "Action"], rows("player")), group(groupName.label, addGroup),
            makeTable(["Allowed group", "Action"], rows("group")));
    }
    world.input.addEventListener("change", draw);
    draw();
    dialog("Dimension access", body(world.label, settings, note));
}

async function essentialLocations(roster) {
    const list = node("div");
    const name = field("Location name");
    const type = choices("Type", [["warp","Warp"], ["jail","Jail"]]);
    const point = locationFields(roster);
    async function read() {
        const data = await op("essentials", {action: "locations"});
        list.replaceChildren(...["warps", "jails"].map(kind => section(kind, makeTable(["Name", "Position", "Action"],
            (data[kind] || []).map(row => [row.name, pointText(row), button("Delete", async () => {
                if (!confirm("Delete " + row.name + "?")) return;
                await op("essentials", {action: kind.slice(0, -1) + "-delete", name: row.name});
                await read();
            })])))));
    }
    dialog("Warps and jails", body(list, fields(name, type), point.controls, button("Save location", async () => {
        await op("essentials", {action: type.input.value + "-set", name: name.input.value, ...point.read()});
        await read();
    })));
    await read();
}

function pointText(row) {
    const point = row.point || row;
    return [point.worldName || point.world_name || "", point.x, point.y, point.z].filter(value => value !== undefined).join(" ");
}

async function jailedPlayers() {
    const list = node("div");
    dialog("Jailed players", list);
    async function read() {
        const data = await op("essentials", {action: "jailed"});
        list.replaceChildren(makeTable(["Player", "Jail", "Remaining", "Action"], (data.jailed || []).map(row => [row.name, row.jail, row.remaining,
            group(button("Release", async () => { await op("essentials", {action: "jail-release", uuid: row.uuid}); await read(); }),
                button("Change time…", () => timedPlayerAction("Change jail time", "Minutes", async minutes => {
                    await op("essentials", {action: "jail-time", uuid: row.uuid, minutes});
                    await read();
                })))])));
    }
    await read();
}

async function worldEntities(roster) {
    const world = choices("World", roster.worlds.map(item => [item.uuid, item.name]));
    const list = node("div");
    async function read() {
        if (!world.input.value) return;
        const data = await op("entities", {action: "list", world: world.input.value});
        list.replaceChildren(makeTable(["Category", "Entity", "Loaded", "Saved", "State"], (data.entities || []).map(row =>
            [row.category, row.type, row.loaded, row.saved,
                button(row.enabled ? "Remove" : "Restore", async () => {
                    if (!confirmTwice("Change this entity group in the selected world?")) return;
                    await op("entities", {action: "toggle", world: world.input.value, type: row.type, enabled: !row.enabled});
                    await read();
                })])));
    }
    world.input.addEventListener("change", run(read));
    dialog("World entities", body(world.label, list));
    await read();
}

async function luckPermsPanel(host) {
    const catalog = await op("luckperms", {action: "catalog"});
    const selected = choices("Group", catalog.groups.map(row => [row.name, row.name]));
    const name = field("New group");
    const tracks = node("div");
    const tools = group(button("Permissions…", () => permissionsView(selected.input.value)),
        button("Create group", async () => {
            await op("luckperms", {action: "group-create", name: name.input.value});
            await luckPermsPanel(host);
        }), button("Delete group", async () => {
            if (!selected.input.value || !confirmTwice("Delete this LuckPerms group?")) return;
            await op("luckperms", {action: "group-delete", name: selected.input.value});
            await luckPermsPanel(host);
        }), button("Settings…", luckSettings));
    const track = field("Track name");
    tracks.replaceChildren(track.label, button("Create track", async () => {
        await op("luckperms", {action: "track-create", name: track.input.value});
        await luckPermsPanel(host);
    }), makeTable(["Track", "Groups", "Actions"], catalog.tracks.map(row => [row.name, row.groups.join(" → "),
        group(button("Append selected group", async () => {
            await op("luckperms", {action: "track-step", name: row.name, group: selected.input.value, step: "append"});
            await luckPermsPanel(host);
        }), button("Delete", async () => {
            if (!confirmTwice("Delete this track?")) return;
            await op("luckperms", {action: "track-delete", name: row.name});
            await luckPermsPanel(host);
        }))])));
    host.replaceChildren(section("Groups", body(fields(selected, name), tools)), section("Tracks", body(tracks)));
}

async function permissionsView(groupName, player) {
    if (!player && !groupName) return;
    const list = node("div");
    const where = player ? {uuid: player.uuid} : {name: groupName};
    const target = player ? "user" : "group";
    const key = field("Permission node");
    const value = check("Allow", true);
    const context = field("Context (key=value, optional)");
    let offset = 0;
    async function read() {
        const data = await op("luckperms", {action: "read-" + target, ...where, offset, query: ""});
        offset = data.offset;
        const previous = button("Prev", () => { offset -= 40; return read(); });
        const next = button("Next", () => { offset += 40; return read(); });
        previous.disabled = offset === 0;
        next.disabled = offset + 40 >= data.total;
        list.replaceChildren(makeTable(["Permission", "Value", "Contexts", "Action"], data.nodes.map(row => [
            row.key, String(row.value), row.contexts.map(item => item.key + "=" + item.value).join(", "),
            button("Remove", async () => {
                await op("luckperms", {action: "remove-node", target, ...where, nodeId: row.id, offset});
                await read();
            })])), group(previous, next));
    }
    dialog(player?.name || groupName, body(list, fields(key, context), value.label, button("Set permission", async () => {
        const contexts = context.input.value.trim().split(",").filter(Boolean).map(part => {
            const index = part.indexOf("=");
            if (index <= 0 || index === part.length - 1) throw new Error("Use key=value for contexts.");
            return {key: part.slice(0, index).trim(), value: part.slice(index + 1).trim()};
        });
        await op("luckperms", {action: "set-node", target, ...where, key: key.input.value, value: value.input.checked, contexts, offset});
        await read();
    })));
    await read();
}

async function luckSettings() {
    const data = (await op("luckperms", {action: "read-settings"})).settings;
    const controls = Object.entries(data).map(([key, value]) => [key, typeof value === "boolean" ? check(key, value) : field(key, value), value]);
    const modal = dialog("LuckPerms settings", body(fields(...controls.map(([, control]) => control)), button("Save", async () => {
        const settings = Object.fromEntries(controls.map(([key, control, old]) => [key, typeof old === "boolean" ? control.input.checked : control.input.value]));
        await op("luckperms", {action: "save-settings", ...settings});
        modal.close();
    })));
}
