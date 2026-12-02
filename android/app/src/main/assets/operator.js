"use strict";

let preferredOperatorHost = "";
let iconsFile = "";

const op = (action, args = {}) => request("operator", {action, args});

function showOperator(screen) {
    let active = true;
    let roster = null;
    let profiles = [];
    let tab = "Online";
    let offset = 0;
    let reader = false;
    let lastView = "";
    let selectedWorld = "";
    let avatars = {};
    let connections = 0;
    const form = node("div");
    const panel = node("div");
    const heading = node("p");
    const contents = node("div");
    const search = field("Search players");
    const profilesBox = choices("Saved server", [["", "New server"]]);
    const host = field("SSH host", preferredOperatorHost);
    preferredOperatorHost = "";
    const user = field("SSH user");
    const password = field("SSH password", "", "password");
    const operator = field("Operator password", "", "password");
    const port = field("SSH port", "22", "number");
    const bridgePort = field("Bridge port", "8765", "number");
    const method = choices("SSH authentication", [["Password", "Password"], ["Private key", "Private key"]], "Password");
    const remember = check("Remember passwords on this device");
    const keyStatus = node("span");
    let keyPath = "";
    const advanced = node("details");
    advanced.append(node("summary", "Advanced"), body(fields(port, bridgePort, method),
        group(button("Choose SSH private key", async () => {
            const file = await native("chooseFile", "key");
            if (file) { keyPath = file; keyStatus.textContent = "Private key selected"; }
        }), keyStatus)));
    const connect = button("Connect", connectServer);
    form.append(section("SSH Connection", body(profilesBox.label, fields(host, user, password, operator),
        advanced, group(remember.label, connect, button("Forget server", forget)))));
    panel.append(heading, group(button("Disconnect", disconnect),
        ...["Online", "Offline", "Bans", "Server"].map(name => button(name, () => {
            tab = name;
            offset = 0;
            redraw();
        }))), search.label, contents);
    panel.hidden = true;
    screen.append(form, panel);

    function showProfiles(chosen = "") {
        profilesBox.input.replaceChildren(node("option", "New server"));
        profilesBox.input.firstChild.value = "";
        for (const profile of profiles) {
            const option = node("option", `${profile.user}@${profile.host}:${profile.port} · Bridge ${profile.bridge}`);
            option.value = profile.identity;
            profilesBox.input.append(option);
        }
        profilesBox.input.value = chosen;
    }

    function applyProfile(profile) {
        host.input.value = profile?.host || "";
        user.input.value = profile?.user || "";
        port.input.value = profile?.port || 22;
        bridgePort.input.value = profile?.bridge || 8765;
        method.input.value = profile?.method || "Password";
        keyPath = profile?.key || "";
        keyStatus.textContent = keyPath ? "Private key selected" : "";
        remember.input.checked = !!(profile && AndroidFinder.getCredentials(profile.identity));
        password.input.value = operator.input.value = "";
        password.input.placeholder = operator.input.placeholder = remember.input.checked ? "Saved" : "";
    }

    profilesBox.input.addEventListener("change", () => applyProfile(profiles.find(p => p.identity === profilesBox.input.value)));
    method.input.addEventListener("change", () => {
        password.input.value = "";
        password.label.firstChild.textContent = method.input.value === "Private key" ? "Key passphrase" : "SSH password";
    });
    search.input.addEventListener("input", () => { offset = 0; redraw(); });

    const initialise = run(async () => {
        profiles = await request("profiles");
        const preferred = profiles.find(p => p.host === host.input.value) || (!host.input.value && profiles[0]);
        showProfiles(preferred?.identity || "");
        if (preferred) applyProfile(preferred);
    });
    initialise();

    async function forget() {
        const identity = profilesBox.input.value;
        if (!identity) return;
        AndroidFinder.rememberCredentials(identity, "");
        profiles = await request("forget", {identity});
        showProfiles();
        applyProfile(null);
    }

    async function connectServer() {
        connect.disabled = true;
        try {
            const details = {host: host.input.value.trim(), user: user.input.value.trim(), port: Number(port.input.value),
                bridge: Number(bridgePort.input.value), method: method.input.value, key: method.input.value === "Private key" ? keyPath : "",
                ssh: password.input.value, password: operator.input.value};
            const saved = profiles.find(p => p.identity === profilesBox.input.value &&
                ["host", "user", "port", "bridge", "method", "key"].every(key => p[key] === details[key]));
            if (saved && remember.input.checked) {
                const protectedValues = AndroidFinder.getCredentials(saved.identity);
                if (protectedValues) {
                    const secrets = JSON.parse(protectedValues);
                    details.ssh ||= secrets.ssh;
                    details.password ||= secrets.password;
                }
            }
            status("Connecting via SSH…");
            let result = await request("connect", {form: details});
            if (result.verify) {
                const verified = await verifyFingerprint(result);
                if (!verified) { status("Connection cancelled."); return; }
                result = await request("connect", {form: details, verified});
            }
            if (!active) { await request("disconnect"); return; }
            connections++;
            roster = result.roster;
            const identity = result.profile.identity;
            const secure = AndroidFinder.rememberCredentials(identity, remember.input.checked
                ? JSON.stringify({ssh: details.ssh, password: details.password}) : "");
            profiles = await request("profiles");
            showProfiles(identity);
            applyProfile(result.profile);
            tab = "Online";
            avatars = {};
            form.hidden = true;
            panel.hidden = false;
            status(secure ? "Connected via SSH" : "Connected via SSH. Android could not save the passwords.");
            redraw();
        } finally {
            connect.disabled = false;
        }
    }

    async function disconnect() {
        await request("disconnect");
        connections++;
        roster = null;
        lastView = "";
        panel.hidden = true;
        form.hidden = false;
        status("Disconnected.");
    }

    async function redraw() {
        if (!roster || reader || !active) return;
        reader = true;
        const view = tab;
        const session = connections;
        try {
            const next = await op("roster");
            if (!active || session !== connections) return;
            roster = next;
            heading.textContent = `${roster.server} · ${roster.minecraft} · ${roster.players.length}/${roster.maximum} online`;
            search.label.hidden = view === "Server" || view === "Bans";
            let data;
            if (view === "Online") {
                const term = search.input.value.toLowerCase();
                data = roster.players.filter(p => p.name.toLowerCase().includes(term) || p.uuid.includes(term));
                const needed = data.slice(offset, offset + 40).filter(p => p.texture && !(p.texture in avatars)).map(p => p.texture);
                if (needed.length) Object.assign(avatars, await op("avatars", {ids: [...new Set(needed)]}));
            } else if (view === "Offline") {
                data = roster.offline_players ? await op("offline", {offset, query: search.input.value}) : null;
            } else if (view === "Bans") {
                data = roster.moderation ? await op("bans") : null;
            } else {
                data = roster.server_settings ? await op("settings") : null;
            }
            if (!active || session !== connections || tab !== view) return;
            const current = JSON.stringify([view, offset, data]);
            if (current === lastView) return;
            lastView = current;
            if (view === "Server") renderSettings(data);
            else if (view === "Bans") renderBans(data);
            else if (view === "Offline") renderOffline(data);
            else renderOnline(data);
        } catch (error) {
            if (active && session === connections) status(error.message);
        } finally {
            reader = false;
        }
    }

    function paging(total) {
        const prev = button("Prev", () => { offset = Math.max(0, offset - 40); redraw(); });
        const next = button("Next", () => { offset += 40; redraw(); });
        prev.disabled = offset === 0;
        next.disabled = offset + 40 >= total;
        return group(prev, next, node("span", `${total} players`));
    }

    function renderOnline(players) {
        if (offset >= players.length && offset) offset = Math.max(0, Math.floor((players.length - 1) / 40) * 40);
        const table = makeTable(["Avatar", "Player", "Ping", "Game mode", "Actions"], players.slice(offset, offset + 40).map(player => [
            icon(avatars[player.texture], 20, "▧"), player.name, String(player.ping), player.mode, button("Actions", () => playerMenu(player)),
        ]));
        contents.replaceChildren(group(button("All online players", () => playerMenu(null))), table, paging(players.length));
    }

    function renderOffline(data) {
        if (!data) { contents.textContent = "Update Bridge to view offline players."; return; }
        offset = data.offset;
        contents.replaceChildren(makeTable(["Player", "UUID", "Actions"], data.players.map(p =>
            [p.name || "Unknown name", p.uuid, button("Actions", () => playerMenu(p, true))])), paging(data.total));
    }

    function renderBans(data) {
        if (!data) { contents.textContent = "Moderation is disabled in Bridge settings."; return; }
        contents.replaceChildren(makeTable(["Player", "Reason", "Expires", "Action"], data.map(player =>
            [player.name, player.reason, player.expires || "Permanent",
                button("Unban", () => act("moderate", {action: "unban", uuid: player.uuid}))])));
    }

    async function act(action, args) {
        const result = await op(action, args);
        status(result && "applied" in result ? `${result.applied} applied · ${result.skipped} skipped` : "Server confirmed the action.");
        redraw();
        return result;
    }

    function playerMenu(player, offline = false) {
        const controls = node("div", null, "row");
        const modal = dialog(player?.name || "All online players", controls);
        const add = (name, action) => controls.append(button(name, async () => { modal.close(); await action(); }));
        const send = (action, options = {}) => player
            ? act("action", {action, options, uuid: player.uuid}) : act("batch", {action, options});
        if (player) {
            add("Copy UUID", () => AndroidFinder.copy(player.uuid));
            if (offline ? roster.offline_inventory : roster.inventory_read) {
                add(offline ? "Saved inventory" : "Open inventory", () => inventoryView(player, offline, roster));
            }
        } else {
            add("Copy UUIDs", () => AndroidFinder.copy(roster.players.map(p => p.uuid).join("\n")));
            if (roster.inventory_read) add("Browse inventories", () => {
                dialog("Online inventories", group(...roster.players.map(p => button(p.name, () => inventoryView(p, false, roster)))));
            });
        }
        if (roster.moderation && (player || roster.bulk_actions)) {
            for (const action of offline ? ["ban"] : ["kick", "ban"]) {
                add(action === "kick" ? "Kick" : "Ban", () => player
                    ? act("moderate", {action, uuid: player.uuid}) : act("batch", {action, options: {}}));
            }
        }
        if (!offline && roster.player_management && (player || roster.bulk_actions)) {
            add("Game Mode", () => dialog("Game Mode", group(...["SURVIVAL", "CREATIVE", "ADVENTURE", "SPECTATOR"].map(mode =>
                button(mode, async () => { await send("gamemode", {mode}); document.querySelector("dialog[open]").close(); })))));
            add("Teleport", () => teleportView(player, roster, send));
            add("Heal & Feed", () => send("heal"));
            add("Kill", () => send("kill"));
            if (!player?.frozen || !player) add("Freeze", () => send("freeze", {value: true}));
            if (player?.frozen || !player) add("Unfreeze", () => send("freeze", {value: false}));
            add("Attributes", () => attributesView(player, roster, send));
        }
        if (player?.name && roster.authme_admin) add("AuthMe", () => authView(player));
        else if (player?.name && roster.plugins.some(entry => entry[0] === "AuthMe")) {
            add("AuthMe Setup", () => dialog("AuthMe Setup", node("p", "Set authme-admin: true in plugins/MinecraftFinderBridge/config.yml and restart the server.")));
        }
    }

    function renderSettings(data) {
        if (!data) { contents.textContent = "Server settings are disabled in Bridge."; return; }
        const rate = field("Tick rate", String(data.tick_rate), "number");
        const world = choices("World", data.worlds.map(w => [w.uuid, w.name]), selectedWorld || data.worlds[0]?.uuid);
        const enabled = check("Enable whitelist", data.whitelist_enabled === true);
        const name = field("Java username");
        const worldPanel = node("div");

        async function change(setting, value, worldId) {
            const payload = {setting, value};
            if (worldId) payload.world = worldId;
            try {
                renderSettings(await op("settings", {change: payload}));
                status("Server setting updated.");
            } catch (error) {
                lastView = "";
                redraw();
                throw error;
            }
        }

        function drawWorld() {
            selectedWorld = world.input.value;
            const selected = data.worlds.find(w => w.uuid === selectedWorld);
            if (!selected) return;
            const pvp = check("PvP", selected.pvp);
            const keep = check("Keep inventory", selected.keep_inventory);
            const weather = choices("Weather", ["clear", "rain", "thunder"].map(x => [x, x]), selected.weather);
            const difficulty = choices("Difficulty", ["PEACEFUL", "EASY", "NORMAL", "HARD"].map(x => [x, x]), selected.difficulty);
            const time = choices("Time", [["", `${selected.time} ticks`], ["1000", "Day"], ["6000", "Noon"], ["13000", "Night"], ["18000", "Midnight"]], "");
            for (const [field, key] of [[pvp, "pvp"], [keep, "keep-inventory"], [weather, "weather"], [difficulty, "difficulty"], [time, "time"]]) {
                field.input.addEventListener("change", run(() => change(key, field.input.type === "checkbox"
                    ? field.input.checked : key === "time" ? Number(field.input.value) : field.input.value, selected.uuid)));
            }
            worldPanel.replaceChildren(group(pvp.label, keep.label), fields(weather, difficulty, time));
        }

        world.input.addEventListener("change", drawWorld);
        drawWorld();
        enabled.input.disabled = data.whitelist_enabled == null;
        enabled.input.addEventListener("change", run(() => change("whitelist-enabled", enabled.input.checked)));
        const add = button("Add", () => change("whitelist-add", name.input.value.trim()));
        add.disabled = data.whitelist_enabled == null;
        contents.replaceChildren(
            section("Server ticks", body(fields(rate), group(button("Apply tick rate", () => change("tick-rate", Number(rate.input.value))),
                button(data.frozen ? "Resume ticks" : "Freeze ticks", () => change("freeze-ticks", !data.frozen))))),
            section("World", body(world.label, worldPanel)),
            section("Whitelist", body(enabled.label, data.whitelist_enabled == null
                ? node("p", "Install Bridge 1.4.0 or later to use Whitelist.")
                : body(group(name.label, add), makeTable(["Allowed player", "Action"], data.whitelisted.map(row =>
                    [row.name || row.uuid, button("Remove", () => change("whitelist-remove", row.uuid))]))))),
        );
    }

    const timer = setInterval(redraw, 2100);
    return () => {
        active = false;
        clearInterval(timer);
        if (roster) request("disconnect").catch(() => {});
    };
}

function verifyFingerprint(challenge) {
    return new Promise(resolve => {
        const verify = field("Verified SHA256 fingerprint");
        const certainty = node("p", `${challenge.host} · ${challenge.algorithm}\n${challenge.verify}`);
        const accept = button("Verify and connect", () => {
            const fingerprint = challenge.changed ? verify.input.value.trim() : challenge.verify;
            if (fingerprint !== challenge.verify) throw new Error("The verified fingerprint must match exactly.");
            resolve(fingerprint);
            window.close();
        });
        const window = dialog(challenge.changed ? "SSH Host Key Changed" : "Verify SSH Host Key", body(certainty,
            node("p", "Compare the fingerprint with your hosting console or trusted SSH client."),
            ...(challenge.changed ? [verify.label] : []), accept));
        window.addEventListener("close", () => resolve(null), {once: true});
    });
}

function teleportView(player, roster, send) {
    const destination = choices("Online player", [["", "Choose"], ...roster.players.filter(p => p.uuid !== player?.uuid)
        .map(p => [p.uuid, p.name])]);
    const world = choices("World", roster.worlds.map(w => [w.uuid, w.name]));
    const x = field("X", "", "number");
    const y = field("Y", "", "number");
    const z = field("Z", "", "number");
    for (const item of [x, y, z]) item.input.step = "any";
    const window = dialog("Teleport", body(destination.label, button("Teleport to player", async () => {
        if (!destination.input.value) throw new Error("Choose an online player.");
        await send("teleport-player", {target: destination.input.value});
        window.close();
    }), fields(world, x, y, z), button("Teleport to coordinates", async () => {
        if (!world.input.value || [x, y, z].some(part => !part.input.value || !Number.isFinite(Number(part.input.value)))) {
            throw new Error("Enter all three coordinates and choose a world.");
        }
        await send("teleport-coordinate", {world: world.input.value, x: Number(x.input.value), y: Number(y.input.value), z: Number(z.input.value)});
        window.close();
    })));
}

async function attributesView(player, roster, send) {
    const sample = player || roster.players[0];
    if (!sample) return;
    const table = node("div");
    const refresh = async () => {
        const data = await op("attrs", {uuid: sample.uuid});
        table.replaceChildren(makeTable(["Attribute", "Base", "Effective", "Default", "Edit"], data.map(row => {
            const value = field("New base", row.base, "number");
            value.input.step = "any";
            return [row.key, String(row.base), String(row.effective), String(row.default),
                group(value.input, button("Apply", async () => {
                    if (!value.input.value) throw new Error("Enter a base value.");
                    await send("attribute", {attribute: row.key, value: Number(value.input.value)});
                    await refresh();
                }), button("Reset", async () => {
                    await send("attribute", player ? {attribute: row.key, value: row.default} : {attribute: row.key, reset: true});
                    await refresh();
                }))];
        })));
    };
    dialog(player ? "Player attributes" : "Online player attributes (sample values)", table);
    await refresh();
}

async function authView(player) {
    const password = field("New password", "", "password");
    const current = node("p");
    async function read() {
        const auth = await op("authme", {action: "status", uuid: player.uuid, name: player.name});
        current.textContent = `${auth.registered ? "Registered" : "Unregistered"} · ${auth.online ? (auth.logged_in ? "Logged in" : "Awaiting login") : "Offline"}`;
        set.disabled = unregister.disabled = !auth.registered;
        logout.disabled = !auth.logged_in;
    }
    async function runAuth(action) {
        const args = {action, uuid: player.uuid, name: player.name};
        if (action === "set-password") {
            if (!password.input.value.trim()) throw new Error("Enter a password.");
            args.password = password.input.value;
            password.input.value = "";
        }
        await op("authme", args);
        current.textContent = "Submitted to AuthMe. Use Refresh to check the account.";
        current.dispatchEvent(new Event("change"));
    }
    const set = button("Set password", () => runAuth("set-password"));
    const unregister = button("Unregister", () => runAuth("unregister"));
    const logout = button("Log Out Player", () => runAuth("logout"));
    current.addEventListener("change", () => { set.disabled = unregister.disabled = logout.disabled = true; });
    dialog(`AuthMe · ${player.name}`, body(current, password.label, group(set, unregister, logout, button("Refresh", read))));
    await read();
}

async function inventoryView(player, offline, roster) {
    let active = true;
    let writing = false;
    let reading = false;
    let selection;
    let current;
    let artwork = {};
    const surface = node("div");
    const hint = node("p", offline ? "Saved inventory · Read only" : "Select or drag a stack.");
    const controls = group(button("Refresh", () => refresh()), button("Item icons", async () => {
        const path = await native("chooseFile", "icons");
        if (path) {
            iconsFile = path;
            artwork = {};
            await loadIcons();
            render();
        }
    }));
    const window = dialog(`Inventory · ${player.name || player.uuid}`, body(hint, surface, controls));

    async function loadIcons() {
        if (!current) return;
        const items = [...new Set(current.slots.map(slot => slot.item))].filter(item => !(item in artwork));
        if (items.length) Object.assign(artwork, await op("artwork", {items, file: iconsFile, version: roster.minecraft}));
    }

    async function refresh() {
        if (!active || writing || reading) return;
        reading = true;
        try {
            const snapshot = await op("inventory", {uuid: player.uuid, offline});
            if (!active || writing) return;
            if (JSON.stringify(snapshot) !== JSON.stringify(current)) {
                current = snapshot;
                await loadIcons();
                if (active) render();
            }
        } catch (error) {
            if (active) hint.textContent = error.message;
        } finally {
            reading = false;
        }
    }

    function render() {
        const occupied = new Map(current.slots.map(entry => [entry.index, entry]));
        const writable = !offline && roster.inventory_write && !!current.revision;

        function cell(index, label) {
            const item = occupied.get(index);
            const display = item?.name || item?.item || label;
            const control = button("", () => {
                if (selection && writable && selection.index !== index) return move(index);
                selection = item && writable ? {index, revision: current.revision} : null;
                hint.textContent = item ? `${display} ×${item.amount}` : label;
                render();
            });
            control.className = "slot" + (selection?.index === index && selection.revision === current.revision ? " active" : "");
            control.title = display;
            control.setAttribute("aria-label", display);
            if (item) {
                control.append(icon(artwork[item.item], 32, item.item.replace("minecraft:", "")));
                if (item.amount > 1) control.append(node("span", item.amount, "amount"));
            }
            if (item && writable) {
                control.draggable = true;
                control.addEventListener("dragstart", event => {
                    selection = {index, revision: current.revision};
                    event.dataTransfer.setData("text/plain", "inventory");
                });
            }
            if (writable) {
                control.addEventListener("dragover", event => event.preventDefault());
                control.addEventListener("drop", run(() => move(index)));
            }
            return control;
        }

        function grid(title, indices, className = "slots") {
            const cells = node("div", null, className);
            cells.append(...indices.map(([index, label]) => cell(index, label)));
            return section(title, body(cells));
        }

        const inventory = Array.from({length: 27}, (_, i) => [i + 9, `Inventory ${i + 10}`]);
        const hotbar = Array.from({length: 9}, (_, i) => [i, `Hotbar ${i + 1}`]);
        surface.replaceChildren(grid("Inventory", inventory), grid("Hotbar", hotbar),
            grid("Equipment", [[39, "Head"], [38, "Chest"], [37, "Legs"], [36, "Feet"], [40, "Off hand"]], "equipment"));
        if (writable && roster.inventory_trash) {
            const trash = button("Trash · Delete stack", () => move(null));
            trash.className = "danger";
            trash.addEventListener("dragover", event => event.preventDefault());
            trash.addEventListener("drop", run(() => move(null)));
            surface.append(trash);
        }
    }

    async function move(target) {
        if (!selection || writing || !active) return;
        if (selection.index === target) return;
        if (selection.revision !== current.revision) {
            selection = null;
            throw new Error("The inventory changed. Select the stack again.");
        }
        const args = {uuid: player.uuid, revision: selection.revision, from: selection.index};
        if (target !== null) args.to = target;
        const trash = target === null;
        writing = true;
        selection = null;
        try {
            current = await op(trash ? "trash" : "move", args);
            if (!active) return;
            await loadIcons();
            hint.textContent = trash ? "Stack deleted." : "Stack moved.";
            render();
        } finally {
            writing = false;
        }
    }

    const timer = offline ? null : setInterval(refresh, 1200);
    window.addEventListener("close", () => {
        active = false;
        if (timer !== null) clearInterval(timer);
    }, {once: true});
    await refresh();
}
