use base64::{Engine, engine::general_purpose::STANDARD};
use eframe::egui::*;
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    io::Read,
    time::{Duration, Instant},
};

type Key = (i32, i32, i32);
struct Tile {
    image: Option<TextureHandle>,
    revision: String,
    checked: Instant,
    pending: bool,
}
pub struct Map {
    pub worlds: Vec<Value>,
    pub world: String,
    center: Vec2,
    scale: f32,
    tiles: HashMap<Key, Tile>,
    pub markers: Vec<Value>,
    pub wide: bool,
    requested: Option<(String, Key)>,
    pub retry: Instant,
    pub next_markers: Instant,
}
impl Default for Map {
    fn default() -> Self {
        Self {
            worlds: vec![],
            world: String::new(),
            center: Vec2::ZERO,
            scale: 2.,
            tiles: HashMap::new(),
            markers: vec![],
            wide: false,
            requested: None,
            retry: Instant::now(),
            next_markers: Instant::now(),
        }
    }
}
fn point(v: &Value) -> Vec2 {
    vec2(
        v["x"].as_f64().unwrap_or_default() as f32,
        v["z"].as_f64().unwrap_or_default() as f32,
    )
}
fn decode(v: &Value) -> Result<ColorImage, String> {
    let bytes = STANDARD
        .decode(v["compressed"].as_str().ok_or("Missing image")?)
        .map_err(|_| "Invalid map encoding")?;
    let mut pixels = Vec::new();
    let mut z = flate2::read::ZlibDecoder::new(bytes.as_slice());
    (&mut z)
        .take(192 * 192 * 3 + 1)
        .read_to_end(&mut pixels)
        .map_err(|_| "Invalid terrain")?;
    if pixels.len() != 192 * 192 * 3 || z.total_in() != bytes.len() as u64 {
        return Err("Invalid map dimensions".into());
    }
    let mut image = ColorImage::from_rgb([192, 192], &pixels);
    for p in &mut image.pixels {
        if *p == Color32::from_rgb(36, 43, 49) {
            *p = Color32::TRANSPARENT;
        }
    }
    Ok(image)
}
impl Map {
    pub fn select(&mut self, i: usize) {
        if let Some(w) = self.worlds.get(i) {
            let id = w["world"].as_str().unwrap_or_default();
            if self.world != id {
                self.world = id.into();
                self.tiles.clear();
                self.markers.clear();
                self.next_markers = Instant::now();
            }
            self.center = point(w);
        }
    }
    pub fn tile(&mut self, ctx: &Context, v: &Value) -> Result<(), String> {
        let Some((world, key)) = self.requested.take() else {
            return Ok(());
        };
        if world != self.world {
            return Ok(());
        }
        let pending = v["pending"].as_bool().unwrap_or(false);
        let rev = v["revision"].as_str().unwrap_or_default().to_string();
        if v["compressed"].is_string() && (!pending || v["available"].as_u64().unwrap_or(0) > 0) {
            let image = ctx.load_texture(format!("{key:?}"), decode(v)?, TextureOptions::NEAREST);
            self.tiles.insert(
                key,
                Tile {
                    image: Some(image),
                    revision: rev,
                    checked: Instant::now(),
                    pending,
                },
            );
        } else {
            let t = self.tiles.entry(key).or_insert_with(|| Tile {
                image: None,
                revision: String::new(),
                checked: Instant::now(),
                pending,
            });
            t.checked = Instant::now();
            t.pending = pending;
        }
        if self.tiles.len() > 256
            && let Some(k) = self
                .tiles
                .iter()
                .min_by_key(|(_, t)| t.checked)
                .map(|(k, _)| *k)
        {
            self.tiles.remove(&k);
        }
        Ok(())
    }
    pub fn draw(&mut self, ui: &mut Ui, ready: bool) -> Option<Value> {
        let mut idx = self
            .worlds
            .iter()
            .position(|w| w["world"] == self.world)
            .unwrap_or(0);
        ui.horizontal(|ui| {
            let old = idx;
            ComboBox::from_id_salt("dimension").show_index(ui, &mut idx, self.worlds.len(), |i| {
                self.worlds[i]["worldName"].as_str().unwrap_or("?")
            });
            if idx != old || ui.button("Go to Spawn").clicked() {
                self.select(idx);
            }
            if ui.button("−").clicked() {
                self.scale = (self.scale / 2.).max(1. / 32.)
            }
            if ui.button("+").clicked() {
                self.scale = (self.scale * 2.).min(16.)
            }
            ui.label(format!("{} px / block", self.scale));
            if ui
                .button(if self.wide {
                    "Exit fullscreen"
                } else {
                    "Fullscreen   F11"
                })
                .clicked()
            {
                self.wide = !self.wide;
                ui.ctx()
                    .send_viewport_cmd(ViewportCommand::Fullscreen(self.wide));
            }
        });
        let (r, p) = ui.allocate_painter(ui.available_size(), Sense::drag());
        p.rect_filled(r.rect, 0., Color32::from_rgb(36, 43, 49));
        let mid = r.rect.center();
        if r.dragged() {
            self.center -= r.drag_delta() / self.scale;
        }
        if let Some(mouse) = r.hover_pos() {
            let wheel = ui.input(|i| i.raw_scroll_delta.y);
            if wheel != 0. {
                let old = self.scale;
                self.scale = (old * if wheel > 0. { 2. } else { 0.5 }).clamp(1. / 32., 16.);
                self.center += (mouse - mid) * (1. / old - 1. / self.scale);
            }
        }
        self.center = self
            .center
            .clamp(Vec2::splat(-29999984.), Vec2::splat(29999984.));
        let mut step = 1;
        while step < 128
            && r.rect.width().max(r.rect.height()) > 192. * step as f32 * self.scale * 4.
        {
            step *= 2;
        }
        let mut layers: Vec<_> = self.tiles.iter().collect();
        layers.sort_by_key(|((_, _, s), t)| (*s == step, t.checked));
        for (&(x, z, s), t) in layers {
            let origin = mid + (vec2(x as f32, z as f32) - self.center) * self.scale;
            let rect = Rect::from_min_size(origin, Vec2::splat(192. * s as f32 * self.scale));
            if rect.intersects(r.rect)
                && let Some(im) = &t.image
            {
                p.image(
                    im.id(),
                    rect,
                    Rect::from_min_max(Pos2::ZERO, pos2(1., 1.)),
                    Color32::WHITE,
                );
            }
        }
        for m in &self.markers {
            let pos = mid + (point(m) - self.center) * self.scale;
            let color = match m["type"].as_str() {
                Some("player") => Color32::LIGHT_GREEN,
                Some("jail") => Color32::LIGHT_RED,
                Some("warp") => Color32::LIGHT_BLUE,
                _ => Color32::YELLOW,
            };
            p.circle_filled(pos, 4., color);
            p.text(
                pos + vec2(7., 0.),
                Align2::LEFT_CENTER,
                m["name"].as_str().unwrap_or("?"),
                FontId::proportional(15.),
                color,
            );
        }
        if let Some(mouse) = r.hover_pos() {
            let q = self.center + (mouse - mid) / self.scale;
            p.text(
                r.rect.left_bottom() + vec2(10., -10.),
                Align2::LEFT_BOTTOM,
                format!("X {}   Z {}", q.x.floor(), q.y.floor()),
                FontId::proportional(16.),
                Color32::WHITE,
            );
        }
        if Instant::now() < self.retry || !ready || r.dragged() || self.world.is_empty() {
            return None;
        }
        let span = 192 * step;
        let a = (self.center - r.rect.size() / 2. / self.scale) / span as f32;
        let b = (self.center + r.rect.size() / 2. / self.scale) / span as f32;
        let mut choices = vec![];
        for i in a.x.floor() as i32..b.x.ceil() as i32 {
            for j in a.y.floor() as i32..b.y.ceil() as i32 {
                let key = (i * span, j * span, step);
                if key.0.abs() > 29999984 || key.1.abs() > 29999984 {
                    continue;
                }
                if self.tiles.get(&key).is_some_and(|t| {
                    t.checked.elapsed() < Duration::from_millis(if t.pending { 750 } else { 30000 })
                }) {
                    continue;
                }
                let dist = (vec2(key.0 as f32, key.1 as f32) + Vec2::splat(span as f32 * 0.5)
                    - self.center)
                    .length_sq();
                choices.push((dist, key));
            }
        }
        let (_, key) = choices.into_iter().min_by(|a, b| a.0.total_cmp(&b.0))?;
        self.requested = Some((self.world.clone(), key));
        Some(
            json!({"action":"map-image","world":self.world,"x":key.0,"z":key.1,"step":step,"height":192,"width":192,"viewer":format!("00000000-0000-4000-8000-{:012x}",((key.0 as u64&0xffffff)<<24)|(key.1 as u64&0xffffff)),"known":self.tiles.get(&key).map(|t|t.revision.as_str()).unwrap_or("")}),
        )
    }
}
#[test]
fn terrain_limits() {
    use std::io::Write;
    for n in [192 * 192 * 3 - 1, 192 * 192 * 3, 192 * 192 * 3 + 1] {
        let mut out = flate2::write::ZlibEncoder::new(Vec::new(), flate2::Compression::fast());
        out.write_all(&vec![255; n]).unwrap();
        let v = json!({"compressed":STANDARD.encode(out.finish().unwrap())});
        assert_eq!(decode(&v).is_ok(), n == 192 * 192 * 3);
    }
}
#[test]
fn late_tile_ignored() {
    let mut m = Map::default();
    m.worlds = vec![json!({"world":"first"}), json!({"world":"second"})];
    m.select(0);
    m.requested = Some((m.world.clone(), (0, 0, 1)));
    m.select(1);
    m.tile(&Context::default(), &json!({"compressed":"invalid"}))
        .unwrap();
    assert!(m.tiles.is_empty());
}
