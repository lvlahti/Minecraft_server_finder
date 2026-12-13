use base64::{Engine, engine::general_purpose::STANDARD};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::path::PathBuf;
use zeroize::{Zeroize, Zeroizing};

pub fn home() -> PathBuf {
    PathBuf::from(std::env::var_os("LOCALAPPDATA").expect("Windows local app data"))
        .join("Minecraft Server Finder")
}

#[derive(Deserialize, Clone, Default)]
#[serde(default)]
pub struct Profile {
    pub host: String,
    pub port: u16,
    pub username: String,
    pub bridge_port: u16,
    pub method: String,
    pub key_file: String,
    pub protected: String,
}

impl Profile {
    pub fn blank() -> Self {
        Self {
            port: 22,
            bridge_port: 8765,
            method: "Password".into(),
            ..Default::default()
        }
    }
    pub fn label(&self) -> String {
        format!(
            "{}@{}:{}  /  {}",
            self.username, self.host, self.port, self.bridge_port
        )
    }
    pub fn valid(&self) -> bool {
        !self.host.is_empty()
            && self.host.len() <= 253
            && self
                .host
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b".:-".contains(&b))
            && !self.username.is_empty()
            && !self
                .username
                .chars()
                .any(|v| v.is_control() || v.is_whitespace())
            && self.port != 0
            && self.bridge_port != 0
    }
    pub fn load() -> Result<Vec<Self>, String> {
        let path = home().join("operator-servers.json");
        if !path.exists() {
            return Ok(vec![]);
        }
        let bytes = std::fs::read(path).map_err(|_| "Cannot read saved servers")?;
        serde_json::from_slice(&bytes).map_err(|_| "Invalid saved servers".into())
    }
    fn entropy(&self) -> [u8; 32] {
        let quote = |s: &str| serde_json::to_string(s).unwrap();
        let context = format!(
            "[{}, {}, {}, {}, {}, {}]",
            quote(&self.host),
            self.port,
            quote(&self.username),
            self.bridge_port,
            quote(&self.method),
            quote(&self.key_file)
        );
        Sha256::new()
            .chain_update(b"Minecraft Server Finder operator profile\0")
            .chain_update(context)
            .finalize()
            .into()
    }
    pub fn unlock(&self) -> Result<Zeroizing<String>, String> {
        let current = self.protected.starts_with("ssh:");
        let mut data = STANDARD
            .decode(
                self.protected
                    .strip_prefix("ssh:")
                    .unwrap_or(&self.protected),
            )
            .map_err(|_| "Invalid protected profile")?;
        let raw = protect(&mut data, &mut self.entropy(), false)?;
        let password = if current {
            serde_json::from_slice::<String>(&raw)
        } else {
            serde_json::from_slice::<(serde::de::IgnoredAny, String)>(&raw).map(|(_, s)| s)
        }
        .map_err(|_| "Invalid SSH data")?;
        Ok(Zeroizing::new(password))
    }
}

fn protect(
    data: &mut [u8],
    entropy: &mut [u8],
    encrypt: bool,
) -> Result<Zeroizing<Vec<u8>>, String> {
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};
    let blob = |v: &mut [u8]| CRYPT_INTEGER_BLOB {
        cbData: v.len() as u32,
        pbData: v.as_mut_ptr(),
    };
    let mut out = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: null_mut(),
    };
    // DPAPI allocates the output with LocalAlloc. All inputs live through this call.
    unsafe {
        let ok = if encrypt {
            CryptProtectData(
                &blob(data),
                null(),
                &blob(entropy),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
        } else {
            CryptUnprotectData(
                &blob(data),
                null_mut(),
                &blob(entropy),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
        };
        if ok == 0 || out.pbData.is_null() {
            return Err("Windows could not unlock this saved profile.".into());
        }
        let raw = std::slice::from_raw_parts_mut(out.pbData, out.cbData as usize);
        let result = Zeroizing::new(raw.to_vec());
        raw.zeroize();
        LocalFree(out.pbData.cast());
        Ok(result)
    }
}

#[test]
fn dpapi_roundtrip() {
    let mut p = Profile {
        host: "example.test".into(),
        username: "test".into(),
        ..Profile::blank()
    };
    for (prefix, data) in [("ssh:", r#""test!" "#), ("", r#"["ignored","test!"]"#)] {
        let cipher = protect(&mut data.as_bytes().to_vec(), &mut p.entropy(), true).unwrap();
        p.protected = format!("{prefix}{}", STANDARD.encode(&*cipher));
        assert_eq!(p.unlock().unwrap().as_str(), "test!");
        let mut other = p.clone();
        other.port += 1;
        assert!(other.unlock().is_err());
    }
}
