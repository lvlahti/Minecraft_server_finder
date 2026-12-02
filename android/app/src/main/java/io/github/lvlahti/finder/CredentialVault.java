package io.github.lvlahti.finder;

import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

final class CredentialVault {
    private static final String KEY = "minecraft-finder-operator";
    private static final int IV_BYTES = 12;
    private final SharedPreferences preferences;

    CredentialVault(SharedPreferences preferences) {
        this.preferences = preferences;
    }

    private SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(KEY)) {
            return (SecretKey) store.getKey(KEY, null);
        }
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    private static byte[] scope(String identity) throws Exception {
        return MessageDigest.getInstance("SHA-256").digest(identity.getBytes(StandardCharsets.UTF_8));
    }

    synchronized String read(String identity) {
        try {
            byte[] context = scope(identity);
            String saved = preferences.getString(Base64.encodeToString(context, Base64.NO_WRAP), "");
            if (saved.isEmpty()) {
                return "";
            }
            byte[] blob = Base64.decode(saved, Base64.NO_WRAP);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, Arrays.copyOf(blob, IV_BYTES)));
            cipher.updateAAD(context);
            return new String(cipher.doFinal(blob, IV_BYTES, blob.length - IV_BYTES), StandardCharsets.UTF_8);
        } catch (Exception unavailable) {
            return "";
        }
    }

    synchronized boolean save(String identity, String secrets) {
        try {
            byte[] context = scope(identity);
            String name = Base64.encodeToString(context, Base64.NO_WRAP);
            if (secrets.isEmpty()) {
                return preferences.edit().remove(name).commit();
            }
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key());
            cipher.updateAAD(context);
            byte[] iv = cipher.getIV();
            byte[] data = cipher.doFinal(secrets.getBytes(StandardCharsets.UTF_8));
            if (iv.length != IV_BYTES) {
                return false;
            }
            byte[] blob = Arrays.copyOf(iv, iv.length + data.length);
            System.arraycopy(data, 0, blob, iv.length, data.length);
            return preferences.edit().putString(name, Base64.encodeToString(blob, Base64.NO_WRAP)).commit();
        } catch (Exception unavailable) {
            return false;
        }
    }
}
