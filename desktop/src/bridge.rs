use crate::profile::{Profile, home};
use base64::{Engine, engine::general_purpose::STANDARD};
use russh::{
    client,
    keys::{self, PublicKeyOrCertificate, known_hosts::known_host_keys_path},
};
use serde_json::Value;
use std::{
    sync::{Arc, mpsc},
    time::Duration,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    time::timeout,
};
use zeroize::Zeroizing;

type Result<T> = std::result::Result<T, String>;
pub struct Login {
    pub profile: Profile,
    pub pass: Zeroizing<String>,
    pub operator: Zeroizing<String>,
}
pub enum Event {
    Key(String, mpsc::Sender<bool>),
    Reply(String, Result<Value>),
    Closed(String),
}
pub struct Request(pub String, pub String, pub Option<Value>);
pub struct Link {
    pub tx: tokio::sync::mpsc::Sender<Request>,
    pub rx: mpsc::Receiver<Event>,
}
struct Verify {
    host: String,
    port: u16,
    events: mpsc::Sender<Event>,
}
impl client::Handler for Verify {
    type Error = russh::Error;
    async fn check_server_key(
        &mut self,
        server: &PublicKeyOrCertificate,
    ) -> std::result::Result<bool, Self::Error> {
        let PublicKeyOrCertificate::PublicKey { key, .. } = server else {
            return Ok(false);
        };
        let path = home().join("operator-known-hosts");
        if path.try_exists().unwrap_or(true) && std::fs::File::open(&path).is_err() {
            return Ok(false);
        }
        let Ok(saved) = known_host_keys_path(&self.host, self.port, &path) else {
            return Ok(false);
        };
        if !saved.is_empty() {
            return Ok(saved.iter().any(|(_, k)| k.key_data() == key.key_data()));
        }
        let (tx, rx) = mpsc::channel();
        let label = format!(
            "{}:{}\n{}",
            self.host,
            self.port,
            key.fingerprint(keys::HashAlg::Sha256)
        );
        if self.events.send(Event::Key(label, tx)).is_err() {
            return Ok(false);
        }
        let approved = tokio::task::spawn_blocking(move || {
            rx.recv_timeout(Duration::from_secs(45)).unwrap_or(false)
        })
        .await
        .unwrap_or(false);
        Ok(approved)
    }
}

fn parse(bytes: &[u8]) -> Result<Value> {
    let pos = bytes
        .windows(4)
        .position(|s| s == b"\r\n\r\n")
        .ok_or("Invalid Bridge response")?;
    if pos > 16384 {
        return Err("Header too large".into());
    }
    let mut lines = std::str::from_utf8(&bytes[..pos])
        .map_err(|_| "Invalid HTTP")?
        .split("\r\n");
    let code = lines
        .next()
        .and_then(|s| s.split_ascii_whitespace().nth(1))
        .and_then(|s| s.parse::<u16>().ok())
        .ok_or("Invalid status")?;
    if code != 200 {
        return Err(match code {
            401 => "Operator password rejected".into(),
            403 => "Permission denied".into(),
            _ => format!("Bridge HTTP {code}"),
        });
    }
    let body = &bytes[pos + 4..];
    let mut length = None;
    let mut json = false;
    for line in lines {
        let (name, v) = line.split_once(':').ok_or("Invalid header")?;
        match name.to_ascii_lowercase().as_str() {
            "content-type" => {
                json = v
                    .split(';')
                    .next()
                    .unwrap_or("")
                    .trim()
                    .eq_ignore_ascii_case("application/json")
            }
            "content-length" if length.is_none() => {
                length = Some(v.trim().parse::<usize>().map_err(|_| "Bad size")?)
            }
            "content-length" | "transfer-encoding" => return Err("Invalid framing".into()),
            _ => {}
        }
    }
    if !json || length != Some(body.len()) || body.len() > 2097152 {
        return Err("Invalid Bridge payload".into());
    }
    let value: Value = serde_json::from_slice(body).map_err(|_| "Invalid Bridge JSON")?;
    if value["protocol"] != 1 {
        return Err("Unsupported Bridge version".into());
    }
    Ok(value)
}

async fn query(
    handle: &client::Handle<Verify>,
    port: u16,
    auth: &str,
    path: &str,
    payload: Option<Value>,
) -> Result<Value> {
    if !path.starts_with("/v1/")
        || !path
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"/_-".contains(&b))
    {
        return Err("Invalid route".into());
    }
    let mut stream = handle
        .channel_open_direct_tcpip("127.0.0.1", port.into(), "127.0.0.1", 0)
        .await
        .map_err(|_| "Bridge unavailable through SSH")?
        .into_stream();
    let (verb, extra) = match payload {
        Some(v) => {
            let body = v.to_string();
            (
                "POST",
                format!(
                    "Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                    body.len(),
                    body
                ),
            )
        }
        None => ("GET", "\r\n".into()),
    };
    let req = Zeroizing::new(format!(
        "{verb} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Basic {auth}\r\nAccept: application/json\r\nAccept-Encoding: identity\r\nConnection: close\r\n{extra}"
    ));
    stream
        .write_all(req.as_bytes())
        .await
        .map_err(|_| "Bridge write failed")?;
    let mut buf = Vec::new();
    stream
        .take(2097152 + 16389)
        .read_to_end(&mut buf)
        .await
        .map_err(|_| "Bridge read failed")?;
    parse(&buf)
}

async fn session(
    mut login: Login,
    tx: mpsc::Sender<Event>,
    mut requests: tokio::sync::mpsc::Receiver<Request>,
) -> Result<()> {
    let p = &login.profile;
    if !p.valid() || login.operator.is_empty() {
        return Err("Check server, username, ports and operator password".into());
    }
    let verifier = Verify {
        host: p.host.clone(),
        port: p.port,
        events: tx.clone(),
    };
    let mut handle = timeout(
        Duration::from_secs(60),
        client::connect(
            Arc::new(client::Config::default()),
            (p.host.as_str(), p.port),
            verifier,
        ),
    )
    .await
    .map_err(|_| "SSH timeout")?
    .map_err(|_| "SSH failed. Check address and host fingerprint. Changed keys are blocked.")?;
    if login.pass.is_empty() && !p.protected.is_empty() {
        login.pass = p.unlock()?;
    }
    let auth = async {
        match p.method.as_str() {
            "Password" => handle
                .authenticate_password(&p.username, login.pass.as_str())
                .await
                .map_err(|_| "Password authentication failed"),
            "Private key" => {
                let key = keys::load_secret_key(
                    &p.key_file,
                    (!login.pass.is_empty()).then_some(login.pass.as_str()),
                )
                .map_err(|_| "Cannot unlock private key")?;
                let hash = handle
                    .best_supported_rsa_hash()
                    .await
                    .map_err(|_| "Key algorithm error")?
                    .flatten();
                handle
                    .authenticate_publickey(
                        &p.username,
                        keys::PrivateKeyWithHashAlg::new(Arc::new(key), hash),
                    )
                    .await
                    .map_err(|_| "Key authentication failed")
            }
            _ => Err("Choose password or private key for this build"),
        }
    };
    if !timeout(Duration::from_secs(15), auth)
        .await
        .map_err(|_| "SSH login timeout")??
        .success()
    {
        return Err("SSH login rejected".into());
    }
    drop(login.pass);
    let plain = Zeroizing::new(format!("finder:{}", login.operator.as_str()));
    let header = Zeroizing::new(STANDARD.encode(plain.as_bytes()));
    drop(plain);
    drop(login.operator);
    let mut initial = true;
    while let Some(Request(tag, path, data)) = requests.recv().await {
        let res = timeout(
            Duration::from_secs(10),
            query(&handle, p.bridge_port, &header, &path, data),
        )
        .await
        .unwrap_or_else(|_| Err("Bridge timed out".into()));
        if initial && let Err(reason) = &res {
            return Err(reason.clone());
        }
        initial = false;
        if tx.send(Event::Reply(tag, res)).is_err() {
            break;
        }
    }
    let _ = handle
        .disconnect(russh::Disconnect::ByApplication, "", "")
        .await;
    Ok(())
}

pub fn connect(login: Login) -> Link {
    let (events, rx) = mpsc::channel();
    let (tx, requests) = tokio::sync::mpsc::channel(8);
    std::thread::spawn(move || {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        if let Err(message) = rt.block_on(session(login, events.clone(), requests)) {
            let _ = events.send(Event::Closed(message));
        }
    });
    Link { tx, rx }
}
#[test]
fn valid_bridge() {
    let resp=b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 14\r\n\r\n{\"protocol\":1}";
    assert!(parse(resp).is_ok());
    assert!(parse(&resp[..resp.len() - 1]).is_err());
    let mut bad = resp.to_vec();
    bad[resp.len() - 2] = b'2';
    assert!(parse(&bad).is_err());
}
