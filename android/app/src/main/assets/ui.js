"use strict";

const $ = id => document.getElementById(id);
let sequence = 0;
const calls = new Map();
let activeView;

window.finderReply = (id, reply) => {
    const pending = calls.get(id);
    if (!pending) return;
    calls.delete(id);
    try {
        const answer = JSON.parse(reply);
        if (answer.error) pending.reject(new Error(answer.error));
        else pending.resolve(answer.value);
    } catch (error) {
        pending.reject(error);
    }
};

function native(method, ...args) {
    return new Promise((resolve, reject) => {
        const id = ++sequence;
        calls.set(id, {resolve, reject});
        AndroidFinder[method](id, ...args);
    });
}

function request(method, args = {}) {
    return native("request", method, JSON.stringify(args));
}

function status(text) {
    $("status").textContent = text || "";
}

function run(action) {
    return async event => {
        if (event) event.preventDefault();
        try {
            await action();
        } catch (error) {
            status(error.message);
        }
    };
}

function node(tag, content, className = "") {
    const item = document.createElement(tag);
    item.className = className;
    if (content !== undefined && content !== null) item.textContent = content;
    return item;
}

function group(...children) {
    const row = node("div", null, "row");
    row.append(...children);
    return row;
}

function body(...children) {
    const panel = node("div", null, "body");
    panel.append(...children);
    return panel;
}

function section(title, content) {
    const panel = node("section");
    panel.append(node("h2", title), content);
    return panel;
}

function button(name, action) {
    const item = node("button", name);
    item.type = "button";
    item.addEventListener("click", run(action));
    return item;
}

function field(name, value = "", type = "text") {
    const label = node("label", name, "field");
    const input = node("input");
    input.type = type;
    input.value = value;
    if (type === "password") input.autocomplete = "off";
    label.append(input);
    return {label, input};
}

function check(name, value = false) {
    const label = node("label", null, "check");
    const input = node("input");
    input.type = "checkbox";
    input.checked = value;
    label.append(input, document.createTextNode(name));
    return {label, input};
}

function choices(name, values, current) {
    const label = node("label", name, "field");
    const input = node("select");
    for (const [value, display] of values) {
        const option = node("option", display);
        option.value = value;
        input.append(option);
    }
    if (current !== undefined) input.value = current;
    label.append(input);
    return {label, input};
}

function fields(...items) {
    const controls = node("div", null, "fields");
    controls.append(...items.map(item => item.label));
    return controls;
}

function dialog(title, content) {
    const item = node("dialog");
    const close = () => item.close();
    item.append(node("h2", title), body(content, group(button("Close", close))));
    item.addEventListener("close", () => item.remove(), {once: true});
    document.body.append(item);
    item.showModal();
    return item;
}

function makeTable(headers, rows) {
    const wrapping = node("div", null, "table-wrap");
    const table = node("table");
    const head = table.createTHead().insertRow();
    for (const label of headers) {
        const cell = node("th");
        cell.append(label);
        head.append(cell);
    }
    const tbody = table.createTBody();
    for (const values of rows) {
        const row = tbody.insertRow();
        for (const value of values) row.insertCell().append(value ?? "—");
    }
    wrapping.append(table);
    return wrapping;
}

function icon(encoded, size, alt) {
    if (!encoded) return node("span", alt);
    const img = node("img");
    img.height = img.width = size;
    img.alt = alt;
    img.src = "data:image/png;base64," + encoded;
    return img;
}

async function save(path) {
    if (path && await native("saveFile", path)) status("File saved.");
}

function setView(title, mount) {
    document.querySelectorAll("dialog[open]").forEach(dialog => dialog.close());
    if (activeView) activeView();
    $("screen").replaceChildren();
    $("screen").className = "";
    $("title").textContent = title;
    status("");
    activeView = mount($("screen"));
}

function home() {
    setView("Minecraft Server Finder", screen => {
        const choices = node("div", null, "chooser");
        choices.append(
            button("Minecraft Server Finder", () => setView("Minecraft Server Finder", showFinder)),
            button("Operator Panel", () => setView("Operator Panel", showOperator)),
        );
        screen.append(section("Choose a mode", body(choices)));
    });
}

$("home").addEventListener("click", home);
document.addEventListener("DOMContentLoaded", home);

async function updatesView() {
    const summary = node("p", "Checking GitHub…");
    const controls = group();
    dialog("Automatic Update", body(summary, controls));
    try {
        const update = await request("checkUpdate");
        if (!update.release) {
            summary.textContent = "Android is up to date. Installed " + update.installed;
            return;
        }
        summary.textContent = update.installed + " → " + update.release.tag;
        controls.append(button("Download & Install", async () => {
            controls.firstChild.disabled = true;
            try {
                summary.textContent = "Downloading and verifying the APK…";
                await request("downloadUpdate", {tag: update.release.tag});
                summary.textContent = "APK verified. Confirm the update in Android.";
                await native("installUpdate");
            } catch (error) {
                summary.textContent = error.message;
            } finally {
                controls.firstChild.disabled = false;
            }
        }));
    } catch (error) {
        summary.textContent = error.message;
    }
}

$("updates").addEventListener("click", run(updatesView));
