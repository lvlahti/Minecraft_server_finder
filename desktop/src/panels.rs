use super::*;
impl App {
    pub fn reload(&mut self) {
        match self.tab {
            0 => match self.sub {
                1 => self.get(
                    "offline",
                    "offline",
                    Some(json!({"offset":self.offset,"query":self.filter,"archived":false})),
                ),
                2 => self.get("bans", "bans", None),
                _ => self.get("players", "players", None),
            },
            1 => self.get("settings", "settings", None),
            2 => {
                if self.map.world.is_empty() {
                    self.get("worlds", "server-map", Some(json!({"action":"map-worlds"})))
                } else {
                    self.map.next_markers = Instant::now() + Duration::from_secs(3);
                    self.get(
                        "markers",
                        "server-map",
                        Some(json!({"action":"map-markers","world":self.map.world})),
                    )
                }
            }
            3 => self.get(
                "health",
                "server-health",
                Some(json!({"action":"server-health"})),
            ),
            _ => {
                if !self.plugin.is_empty() {
                    if self.file.is_empty() {
                        self.get(
                            "files",
                            "plugins",
                            Some(json!({"action":"config-files","plugin":self.plugin})),
                        )
                    } else {
                        self.get("document","plugins",Some(json!({"action":"config-read","plugin":self.plugin,"file":self.file})))
                    }
                }
            }
        }
    }
    fn change(&mut self, label: String, path: &str, v: Value) {
        if !self.pending.contains("write") {
            self.confirm = Some((
                label,
                Request("write".into(), format!("/v1/{path}"), Some(v)),
            ))
        }
    }
    pub fn panel(&mut self, ui: &mut Ui) {
        let v = self.data["players"].clone();
        let now = Instant::now();
        if now >= self.next {
            self.next = now + Duration::from_secs(4);
            self.get("players", "players", None);
            if self.tab == 3 {
                self.reload()
            }
        }
        if self.tab == 2
            && ui.input(|i| i.key_pressed(Key::F11) || self.map.wide && i.key_pressed(Key::Escape))
        {
            self.map.wide = !self.map.wide;
            ui.ctx()
                .send_viewport_cmd(ViewportCommand::Fullscreen(self.map.wide));
        }
        if !self.map.wide {
            ui.horizontal_wrapped(|ui| {
                ui.heading("Operator Panel");
                ui.label(format!(
                    "{}  {}     {} / {} online",
                    s(&v["server"]),
                    s(&v["minecraft"]),
                    rows(&v["players"]).len(),
                    display(&v["maxPlayers"])
                ));
                if ui.button("Disconnect").clicked() {
                    self.reset()
                }
            });
            if !self.data.contains_key("players") {
                return;
            }
            ui.horizontal_wrapped(|ui| {
                for (i, t) in TABS.iter().enumerate() {
                    if ui.selectable_label(self.tab == i, *t).clicked() {
                        self.tab = i;
                        self.reload()
                    }
                }
                if ui.button("Refresh").clicked() {
                    self.reload()
                }
                if !self.pending.is_empty() {
                    ui.spinner();
                }
            });
            ui.separator();
        }
        match self.tab {
            0 => self.players(ui, &v),
            1 => self.settings(ui),
            2 => {
                if !self.map.world.is_empty() && now >= self.map.next_markers {
                    self.reload()
                }
                if self.map.worlds.is_empty() {
                    ui.label("Waiting for map data");
                } else if let Some(req) = self.map.draw(ui, !self.pending.contains("tile")) {
                    self.get("tile", "server-map", Some(req))
                }
            }
            3 => {
                if let Some(h) = self.data.get("health") {
                    ScrollArea::vertical().show(ui, |ui| {
                        for (k, v) in h.as_object().into_iter().flatten() {
                            if k != "protocol" {
                                ui.horizontal_wrapped(|ui| {
                                    ui.strong(k);
                                    ui.label(display(v));
                                });
                            }
                        }
                    });
                }
            }
            _ => self.plugins(ui, &v),
        }
    }
    fn players(&mut self, ui: &mut Ui, v: &Value) {
        ui.horizontal_wrapped(|ui| {
            for (i, n) in ["Online", "Offline", "Bans"].iter().enumerate() {
                if ui.selectable_label(self.sub == i, *n).clicked() {
                    self.sub = i;
                    self.offset = 0;
                    self.filter.clear();
                    self.reload()
                }
            }
            ui.label("Player");
            ui.text_edit_singleline(&mut self.filter);
            if ui.button("Search").clicked() {
                self.offset = 0;
                self.reload()
            }
            if self.sub == 1 {
                if ui
                    .add_enabled(self.offset > 0, Button::new("Prev"))
                    .clicked()
                {
                    self.offset = self.offset.saturating_sub(40);
                    self.reload()
                }
                if ui
                    .add_enabled(
                        self.data
                            .get("offline")
                            .and_then(|x| x["total"].as_u64())
                            .unwrap_or(0)
                            > self.offset as u64 + 40,
                        Button::new("Next"),
                    )
                    .clicked()
                {
                    self.offset += 40;
                    self.reload()
                }
            }
        });
        ui.horizontal_wrapped(|ui| {
            ui.label("Reason");
            ui.text_edit_singleline(&mut self.reason);
            if self.sub == 0 {
                ui.label("Give item");
                ui.text_edit_singleline(&mut self.item);
                ui.add(DragValue::new(&mut self.amount).range(1..=64));
            }
        });
        let Some(d) = self
            .data
            .get(["players", "offline", "bans"][self.sub])
            .cloned()
        else {
            return;
        };
        let list = rows(&d[if self.sub == 2 { "bans" } else { "players" }]);
        ScrollArea::both().show(ui,|ui|{
 Grid::new(("roster",self.sub)).striped(true).spacing([18.,10.]).show(ui,|ui|{
 let cols:&[&str]=if self.sub==2{&["name","reason","expires"]}else{&["name","role","mode","ping","lastLogin","remainingMillis"]};
 for c in cols{ui.strong(if *c=="remainingMillis"{"Time left"}else{*c});}ui.strong("Actions");ui.end_row();
 for x in list{
 let name=s(&x["name"]);let id=s(&x["uuid"]);
 if self.sub!=1&&!name.to_lowercase().contains(&self.filter.to_lowercase()){continue}
 for c in cols{
 if *c=="remainingMillis"&&let Some(t)=x[*c].as_i64(){ui.label(if t<0{"Unlimited".into()}else{format!("{} min",t/60000)});}
 else{ui.label(display(&x[*c]));}
 }
 ui.horizontal(|ui|{
 if id.is_empty()||!id.bytes().all(|b|b.is_ascii_hexdigit()||b==b'-'){return}
 if self.sub!=2&&v[if self.sub==0{"inventoryRead"}else{"offlineInventory"}]==true&&ui.button("Inventory").clicked(){
 self.get("inventory",&format!("{}inventory/{id}",if self.sub==1{"offline-"}else{""}),None)}
 if self.sub==0&&v["playerManagement"]==true{
 if ui.button("Heal").clicked(){self.change(format!("Heal {name}?"),"player-action",json!({"action":"heal","uuid":id}))}
 if ui.button("Give").clicked(){self.change(format!("Give {} x{} to {name}?",self.item,self.amount),"player-action",json!({"action":"give-item","uuid":id,"item":self.item,"amount":self.amount}))}
 }
 if v["moderation"]==true{
 for a in ["kick",if self.sub==2||x["banned"]==true{"unban"}else{"ban"}]{
 if a=="kick"&&self.sub!=0{continue}
 if ui.button(a).clicked(){self.change(format!("{a} {name}?  {}",self.reason),"moderation",json!({"action":a,"uuid":id,"reason":self.reason}))}
 }
 }
 });ui.end_row();
 }
 });
 });
    }
    fn settings(&mut self, ui: &mut Ui) {
        let Some(v) = self.data.get("settings").cloned() else {
            return;
        };
        ScrollArea::vertical().show(ui, |ui| {
            ui.horizontal_wrapped(|ui|{
 ui.strong("Default game mode");
 for mode in ["SURVIVAL","ADVENTURE","CREATIVE","SPECTATOR"]{
 if ui.selectable_label(v["defaultGameMode"]==mode,mode).clicked(){self.change(format!("Default game mode: {mode}?"),"settings",json!({"setting":"default-game-mode","value":mode}))}
 }
 });
 ui.collapsing("Server properties",|ui|{
 ui.label("These changes take effect after a server restart.");
 let mut settings=rows(&v["startupProperties"]).to_vec();
 for (key,field,min,max) in [("max-players","configuredMaxPlayers",1,i32::MAX),("view-distance","configuredViewDistance",3,32)]{
 if v[field].is_number(){settings.push(json!({"key":key,"value":display(&v[field]),"min":min,"max":max,"number":true}))}
 }
 Grid::new("properties").striped(true).show(ui,|ui|{
 for x in settings{
 let key=s(&x["key"]);let old=s(&x["value"]);let choices=s(&x["choices"]);
 ui.label(key);
 let edit=self.props.entry(key.into()).or_insert_with(||old.into());
 let valid=if choices.contains(','){
 ComboBox::from_id_salt(key).selected_text(edit.as_str()).show_ui(ui,|ui|{
 for choice in choices.split(','){ui.selectable_value(edit,choice.into(),choice);}
 });choices.split(',').any(|c|c==edit)
 }else{
 ui.text_edit_singleline(edit);
 choices.starts_with('@')||edit.parse::<i64>().is_ok_and(|n|n>=x["min"].as_i64().unwrap_or(0)&&n<=x["max"].as_i64().unwrap_or(0))
 };
 if ui.add_enabled(valid&&edit!=old,Button::new("Apply")).clicked(){
 let body=if x["number"]==true{json!({"setting":key,"value":edit.parse::<i64>().unwrap()})}else{json!({"setting":"startup-property","key":key,"value":edit})};
 let label=format!("Change {key} from {old} to {edit}?");
 self.change(label,"settings",body);
 }
 if ui.button("Reset field").clicked(){self.props.remove(key);}
 ui.end_row();
 }
 });
 });
 for w in rows(&v["worlds"]) {
                ui.group(|ui| {
                    ui.heading(s(&w["name"]));
                    for (key, setting) in [("pvp", "pvp"), ("keepInventory", "keep-inventory")] {
                        if let Some(mut b) = w[key].as_bool()
                            && ui.checkbox(&mut b, key).changed()
                        {
                            self.change(
                                format!("{}: {key} = {b}", w["name"]),
                                "settings",
                                json!({"world":w["uuid"],"setting":setting,"value":b}),
                            )
                        }
                    }
                    for (key, options) in [
                        (
                            "weather",
                            vec![json!("clear"), json!("rain"), json!("thunder")],
                        ),
                        (
                            "difficulty",
                            vec![
                                json!("PEACEFUL"),
                                json!("EASY"),
                                json!("NORMAL"),
                                json!("HARD"),
                            ],
                        ),
                        (
                            "time",
                            vec![json!(0), json!(6000), json!(12000), json!(18000)],
                        ),
                    ] {
                        ui.horizontal_wrapped(|ui| {
                            ui.label(format!("{}  {}", key, display(&w[key])));
                            for o in options {
                                if ui.button(display(&o)).clicked() {
                                    self.change(
                                        format!("{}: {key} = {o}", w["name"]),
                                        "settings",
                                        json!({"world":w["uuid"],"setting":key,"value":o}),
                                    )
                                }
                            }
                        });
                    }
                });
            }
        });
    }
    fn plugins(&mut self, ui: &mut Ui, v: &Value) {
        ui.horizontal_wrapped(|ui| {
            for p in rows(&v["configPlugins"]) {
                if ui.selectable_label(self.plugin == s(p), s(p)).clicked()
                    && !self.pending.contains("files")
                    && !self.pending.contains("document")
                {
                    self.plugin = s(p).into();
                    self.file.clear();
                    self.field.clear();
                    self.data.remove("files");
                    self.data.remove("document");
                    self.reload()
                }
            }
        });
        if self.plugin.is_empty() {
            ui.label(display(&v["plugins"]));
            return;
        }
        if let Some(f) = self.data.get("files").cloned() {
            ui.horizontal_wrapped(|ui| {
                for x in rows(&f["files"]) {
                    if ui.selectable_label(self.file == s(x), s(x)).clicked()
                        && !self.pending.contains("document")
                    {
                        self.file = s(x).into();
                        self.field.clear();
                        self.data.remove("document");
                        self.reload()
                    }
                }
            });
        }
        if let Some(doc) = self.data.get("document").cloned() {
            if !self.field.is_empty() {
                ui.strong(&self.field);
                ui.text_edit_multiline(&mut self.edit);
                if ui.button("Save setting").clicked() {
                    if let Ok(value) = serde_json::from_str::<Value>(&self.edit) {
                        self.change(format!("Save {} in {}?",self.field,self.file),"plugins",json!({"action":"config-set","plugin":self.plugin,"file":self.file,"revision":doc["revision"],"key":self.field,"value":value}))
                    } else {
                        self.note = "Invalid value. Keep quotes around text.".into()
                    }
                }
            }
            ScrollArea::vertical().show(ui, |ui| {
                for x in rows(&doc["fields"]) {
                    if ui
                        .selectable_label(
                            self.field == s(&x["key"]),
                            format!("{}   {}", s(&x["key"]), display(&x["value"])),
                        )
                        .on_hover_text(s(&x["help"]))
                        .clicked()
                    {
                        self.field = s(&x["key"]).into();
                        self.edit = x["value"].to_string()
                    }
                }
            });
        }
    }
}
