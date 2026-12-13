#![windows_subsystem = "windows"]
mod bridge;
mod map;
mod panels;
mod profile;
use bridge::{Event, Link, Login, Request};
use eframe::egui::*;
use profile::Profile;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    sync::mpsc::Sender,
    time::{Duration, Instant},
};
use zeroize::Zeroizing;
const TABS: [&str; 5] = ["Players", "Server", "Map", "Health", "Plugins"];
fn s(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn display(v: &Value) -> String {
    match v {
        Value::Null => "—".into(),
        Value::String(x) => x.clone(),
        _ => v.to_string(),
    }
}
fn rows(v: &Value) -> &[Value] {
    v.as_array().map(Vec::as_slice).unwrap_or_default()
}
struct App {
    dirt: TextureHandle,
    profiles: Vec<Profile>,
    p: Profile,
    saved: bool,
    pass: Zeroizing<String>,
    op: Zeroizing<String>,
    link: Option<Link>,
    key: Option<(String, Sender<bool>)>,
    note: String,
    tab: usize,
    sub: usize,
    filter: String,
    pending: HashSet<String>,
    data: HashMap<String, Value>,
    next: Instant,
    map: map::Map,
    confirm: Option<(String, Request)>,
    reason: String,
    item: String,
    amount: u32,
    offset: usize,
    plugin: String,
    file: String,
    edit: String,
    field: String,
    props: HashMap<String, String>,
    smoke: Option<usize>,
}
impl App {
    fn new(ctx: &Context, smoke: bool) -> Self {
        let mut fonts = FontDefinitions::default();
        fonts.font_data.insert(
            "mc".into(),
            FontData::from_static(include_bytes!("../../assets/fonts/Minecraft.otf")).into(),
        );
        fonts
            .families
            .get_mut(&FontFamily::Proportional)
            .unwrap()
            .insert(0, "mc".into());
        ctx.set_fonts(fonts);
        ctx.style_mut(|st| {
            st.spacing.button_padding = vec2(14., 8.);
            st.spacing.item_spacing = vec2(8., 8.);
            st.text_styles
                .insert(TextStyle::Body, FontId::proportional(16.));
            st.text_styles
                .insert(TextStyle::Button, FontId::proportional(16.));
            let v = &mut st.visuals;
            v.override_text_color = Some(Color32::from_rgb(246, 242, 234));
            v.extreme_bg_color = Color32::from_gray(18);
            v.selection.bg_fill = Color32::from_rgb(95, 84, 69);
            let w = &mut v.widgets;
            for (x, c) in [
                (&mut w.inactive, 76),
                (&mut w.hovered, 106),
                (&mut w.active, 54),
                (&mut w.open, 65),
            ] {
                x.corner_radius = CornerRadius::ZERO;
                x.weak_bg_fill = Color32::from_gray(c);
                x.bg_stroke = Stroke::new(
                    2_f32,
                    if c == 106 {
                        Color32::WHITE
                    } else {
                        Color32::BLACK
                    },
                );
            }
        });
        let im = image::load_from_memory(include_bytes!("../../assets/dirt-texture.png"))
            .unwrap()
            .to_rgba8();
        let dirt = ctx.load_texture(
            "dirt",
            ColorImage::from_rgba_unmultiplied([im.width() as _, im.height() as _], &im),
            TextureOptions {
                wrap_mode: TextureWrapMode::Repeat,
                ..TextureOptions::NEAREST
            },
        );
        let profiles = if smoke { Ok(vec![]) } else { Profile::load() };
        let note = profiles
            .as_ref()
            .err()
            .cloned()
            .unwrap_or("Disconnected".into());
        Self {
            dirt,
            profiles: profiles.unwrap_or_default(),
            note,
            p: Profile::blank(),
            saved: false,
            pass: Default::default(),
            op: Default::default(),
            link: None,
            key: None,
            tab: 0,
            sub: 0,
            filter: String::new(),
            pending: Default::default(),
            data: Default::default(),
            next: Instant::now(),
            map: Default::default(),
            confirm: None,
            reason: String::new(),
            item: "minecraft:diamond".into(),
            amount: 1,
            offset: 0,
            plugin: String::new(),
            file: String::new(),
            edit: String::new(),
            field: String::new(),
            props: Default::default(),
            smoke: smoke.then_some(0),
        }
    }
    fn send(&mut self, r: Request) {
        if self.pending.contains(&r.0) {
            return;
        }
        if let Some(l) = &self.link {
            let tag = r.0.clone();
            if l.tx.try_send(r).is_ok() {
                self.pending.insert(tag);
            } else {
                self.note = "Request queue busy".into()
            }
        }
    }
    fn get(&mut self, k: &str, path: &str, data: Option<Value>) {
        self.send(Request(k.into(), format!("/v1/{path}"), data))
    }
    fn reset(&mut self) {
        self.link = None;
        self.pending.clear();
        self.data.clear();
        self.key = None;
        self.confirm = None;
        self.map = Default::default();
        self.props.clear();
        self.tab = 0;
        self.sub = 0;
        self.offset = 0;
        self.filter.clear();
        self.plugin.clear();
        self.file.clear();
        self.field.clear();
        self.edit.clear();
        self.reason.clear();
        self.note = "Disconnected".into();
    }
    fn receive(&mut self, ctx: &Context) {
        while let Some(ev) = self.link.as_ref().and_then(|l| l.rx.try_recv().ok()) {
            match ev {
                Event::Closed(e) => {
                    if self.map.wide {
                        ctx.send_viewport_cmd(ViewportCommand::Fullscreen(false));
                    }
                    self.reset();
                    self.note = e
                }
                Event::Key(k, t) => self.key = Some((k, t)),
                Event::Reply(tag, res) => {
                    self.pending.remove(&tag);
                    let v = match res {
                        Ok(v) => v,
                        Err(e) => {
                            self.note = e;
                            self.next = Instant::now() + Duration::from_secs(5);
                            if tag == "tile" {
                                self.map.retry = self.next;
                            }
                            continue;
                        }
                    };
                    match tag.as_str() {
                        "tile" => {
                            if let Err(e) = self.map.tile(ctx, &v) {
                                self.note = e
                            }
                        }
                        "worlds" => {
                            self.map.worlds = rows(&v["worlds"]).to_vec();
                            self.map.select(0)
                        }
                        "markers" => {
                            if v["world"] == self.map.world || v["world"].is_null() {
                                self.map.markers = rows(&v["markers"]).to_vec()
                            }
                        }
                        "write" => {
                            self.note = "Action completed".into();
                            self.data.retain(|k, _| k == "players" || k == "files");
                            self.next = Instant::now();
                            self.field.clear();
                            self.reload()
                        }
                        _ => {
                            if tag == "players" && !self.data.contains_key("players") {
                                self.note = "Connected via SSH".into()
                            }
                            if tag == "document" {
                                self.field.clear();
                            }
                            self.data.insert(tag, v);
                        }
                    }
                }
            }
        }
    }
    fn login(&mut self, ui: &mut Ui) {
        ui.vertical_centered(|ui| {
            ui.add_space(28.);
            ui.heading("Minecraft Server Finder");
            ui.add_space(22.);
            let label = if self.saved {
                self.p.label()
            } else {
                "New server".into()
            };
            ComboBox::from_id_salt("servers")
                .selected_text(label)
                .width(380.)
                .show_ui(ui, |ui| {
                    for p in std::iter::once(None).chain(self.profiles.iter().map(Some)) {
                        if ui
                            .button(p.map(Profile::label).unwrap_or("New server".into()))
                            .clicked()
                        {
                            self.saved = p.is_some();
                            self.p = p.cloned().unwrap_or_else(Profile::blank);
                            self.pass = Default::default();
                            self.op = Default::default();
                        }
                    }
                });
            ui.add_space(8.);
            ui.allocate_ui_with_layout(vec2(400., 300.), Layout::top_down(Align::Min), |ui| {
                Grid::new("credentials").spacing([12., 15.]).show(ui, |ui| {
                    let p = &mut self.p;
                    ui.add_enabled_ui(!self.saved, |ui| {
                        ui.label("SSH host");
                    });
                    ui.add_enabled(!self.saved, TextEdit::singleline(&mut p.host));
                    ui.end_row();
                    ui.label("SSH user");
                    ui.add_enabled(!self.saved, TextEdit::singleline(&mut p.username));
                    ui.end_row();
                    ui.label("SSH port");
                    ui.add_enabled(!self.saved, DragValue::new(&mut p.port).range(1..=65535));
                    ui.end_row();
                    ui.label("Bridge port");
                    ui.add_enabled(
                        !self.saved,
                        DragValue::new(&mut p.bridge_port).range(1..=65535),
                    );
                    ui.end_row();
                    ui.label("Authentication");
                    ui.add_enabled_ui(!self.saved, |ui| {
                        ComboBox::from_id_salt("method")
                            .selected_text(&p.method)
                            .show_ui(ui, |ui| {
                                for m in ["Password", "Private key"] {
                                    ui.selectable_value(&mut p.method, m.to_string(), m);
                                }
                            });
                    });
                    ui.end_row();
                    if p.method == "Private key" {
                        ui.label("Key file");
                        ui.add_enabled(!self.saved, TextEdit::singleline(&mut p.key_file));
                        ui.end_row()
                    }
                    ui.label("SSH secret");
                    ui.add(
                        TextEdit::singleline(&mut *self.pass)
                            .password(true)
                            .hint_text(if p.protected.is_empty() {
                                "Password / passphrase"
                            } else {
                                "Saved in Windows"
                            }),
                    );
                    ui.end_row();
                    ui.label("Operator password");
                    ui.add(TextEdit::singleline(&mut *self.op).password(true));
                    ui.end_row();
                });
            });
            if self.link.is_some() {
                if ui.button("Cancel").clicked() {
                    self.reset()
                }
            } else if ui
                .add_enabled(
                    self.p.valid() && !self.op.is_empty(),
                    Button::new("Connect").min_size(vec2(380., 40.)),
                )
                .clicked()
            {
                self.link = Some(bridge::connect(Login {
                    profile: self.p.clone(),
                    pass: std::mem::take(&mut self.pass),
                    operator: std::mem::take(&mut self.op),
                }));
                self.note = "Connecting...".into();
                self.get("players", "players", None);
            }
        });
    }
}
impl eframe::App for App {
    fn update(&mut self, ctx: &Context, _: &mut eframe::Frame) {
        self.receive(ctx);
        if let Some(i) = self.smoke {
            if i == 2 {
                self.map.worlds = vec![json!({"world":"test","worldName":"Overworld","x":0,"z":0})];
                self.map.select(0);
                self.map.markers = vec![json!({"name":"Spawn","type":"spawn","x":12,"z":30})];
                self.data.insert(
                    "settings".into(),
                    json!({"worlds":[{"name":"world","pvp":true,"keepInventory":false}]}),
                );
                self.data.insert("health".into(), json!({"tps":[20,20,20]}));
                self.data.insert(
                    "document".into(),
                    json!({"fields":[{"key":"example","value":true}]}),
                );
                self.plugin = "Test".into();
            }
            if i >= 2 {
                self.data.insert(
                    "players".into(),
                    json!({"server":"Test","configPlugins":["Test"],"players":[{"name":"Steve","ping":23}]}),
                );
                self.tab = (i - 2) / 2 % 5;
            }
            if i >= 12 {
                ctx.send_viewport_cmd(ViewportCommand::Close)
            }
            self.smoke = Some(i + 1);
            ctx.request_repaint();
        }
        if self.link.is_some() {
            ctx.request_repaint_after(Duration::from_millis(60))
        }
        CentralPanel::default()
            .frame(Frame::NONE.inner_margin(14))
            .show(ctx, |ui| {
                let rect = ctx.screen_rect();
                ui.painter().image(
                    self.dirt.id(),
                    rect,
                    Rect::from_min_size(Pos2::ZERO, rect.size() / 88.),
                    Color32::from_gray(135),
                );
                Frame::NONE
                    .fill(Color32::from_black_alpha(164))
                    .inner_margin(14)
                    .show(ui, |ui| {
                        ui.set_min_size(ui.available_size());
                        ui.with_layout(Layout::bottom_up(Align::Min), |ui| {
                            ui.colored_label(Color32::from_rgb(245, 214, 154), &self.note);
                            ui.allocate_ui_with_layout(
                                ui.available_size(),
                                Layout::top_down(Align::Min),
                                |ui| {
                                    if self.data.contains_key("players") {
                                        self.panel(ui)
                                    } else {
                                        self.login(ui)
                                    }
                                },
                            );
                        });
                    });
            });
        if let Some((msg, _)) = &self.key {
            let mut answer = None;
            Modal::new(Id::new("trust")).show(ctx, |ui| {
                ui.heading("Verify SSH host key");
                ui.label(self.p.label());
                ui.label(msg);
                ui.label("Check this fingerprint with your server administrator.");
                if ui.button("Reject").clicked() {
                    answer = Some(false)
                }
                if ui.button("Trust this session").clicked() {
                    answer = Some(true)
                }
            });
            if let Some(a) = answer {
                let _ = self.key.take().unwrap().1.send(a);
            }
        }
        if let Some((msg, _)) = &self.confirm {
            let mut choice = None;
            Modal::new(Id::new("confirm")).show(ctx, |ui| {
                ui.heading("Confirm change");
                ui.label(msg);
                ui.horizontal(|ui| {
                    if ui.button("Cancel").clicked() {
                        choice = Some(false)
                    }
                    if ui.button("Apply").clicked() {
                        choice = Some(true)
                    }
                });
            });
            if let Some(ok) = choice {
                let (_, r) = self.confirm.take().unwrap();
                if ok {
                    self.send(r)
                }
            }
        }
        if self.data.contains_key("inventory") {
            let mut open = true;
            Window::new("Inventory")
                .open(&mut open)
                .vscroll(true)
                .show(ctx, |ui| {
                    for x in rows(&self.data["inventory"]["slots"]) {
                        ui.label(format!(
                            "{} {}   {}   x{}",
                            s(&x["section"]),
                            x["slot"],
                            s(&x["item"]),
                            x["amount"]
                        ));
                    }
                });
            if !open {
                self.data.remove("inventory");
            }
        }
    }
}
fn main() -> eframe::Result<()> {
    let smoke = std::env::args().any(|x| x == "--self-test");
    let opt = eframe::NativeOptions {
        viewport: ViewportBuilder::default()
            .with_inner_size([1260., 800.])
            .with_min_inner_size([850., 580.])
            .with_visible(!smoke),
        ..Default::default()
    };
    eframe::run_native(
        "Minecraft Server Finder",
        opt,
        Box::new(move |cc| Ok(Box::new(App::new(&cc.egui_ctx, smoke)))),
    )
}
