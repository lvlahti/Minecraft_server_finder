package io.github.lvlahti.finderbridge;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;

final class BridgePassword {
    private static final int ITERATIONS = 600_000;
    private static final String USER = "finder:";
    private final byte[] salt;
    private final byte[] verifier;
    private volatile byte[] authenticated;

    private BridgePassword(byte[] salt, byte[] verifier, byte[] authenticated) {
        this.salt = salt;
        this.verifier = verifier;
        this.authenticated = authenticated;
    }

    static boolean valid(String password) {
        return !password.isBlank() && password.codePointCount(0, password.length()) <= 128
                && password.codePoints().noneMatch(Character::isISOControl);
    }

    static BridgePassword create(String password) {
        if (!valid(password)) {
            throw new IllegalArgumentException("Invalid operator password.");
        }
        byte[] salt = new byte[16];
        new SecureRandom().nextBytes(salt);
        return new BridgePassword(salt, derive(password, salt), digest(password));
    }

    static BridgePassword restore(String stored) {
        if (!stored.matches("1:[0-9a-f]{32}:[0-9a-f]{64}")) {
            throw new IllegalArgumentException("Invalid operator password verifier.");
        }
        String[] parts = stored.split(":");
        return new BridgePassword(HexFormat.of().parseHex(parts[1]), HexFormat.of().parseHex(parts[2]), null);
    }

    String stored() {
        return "1:" + HexFormat.of().formatHex(salt) + ":" + HexFormat.of().formatHex(verifier);
    }

    boolean authorizes(String header) {
        if (!header.startsWith("Basic ") || header.length() > 720) {
            return false;
        }
        try {
            String credentials = StandardCharsets.UTF_8.newDecoder()
                    .decode(ByteBuffer.wrap(Base64.getDecoder().decode(header.substring(6)))).toString();
            if (!credentials.startsWith(USER)) {
                return false;
            }
            String password = credentials.substring(USER.length());
            if (!valid(password)) {
                return false;
            }
            // Requests reuse the same password. Run the expensive verifier once after a restart.
            byte[] candidate = digest(password);
            byte[] accepted = authenticated;
            if (accepted != null) {
                return MessageDigest.isEqual(accepted, candidate);
            }
            if (!MessageDigest.isEqual(verifier, derive(password, salt))) {
                return false;
            }
            authenticated = candidate;
            return true;
        } catch (IllegalArgumentException | CharacterCodingException invalid) {
            return false;
        }
    }

    private static byte[] derive(String password, byte[] salt) {
        char[] secret = password.toCharArray();
        PBEKeySpec spec = new PBEKeySpec(secret, salt, ITERATIONS, 256);
        try {
            return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
        } catch (GeneralSecurityException unavailable) {
            throw new IllegalStateException("Password verification is unavailable.", unavailable);
        } finally {
            spec.clearPassword();
            Arrays.fill(secret, '\0');
        }
    }

    private static byte[] digest(String password) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(password.getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException unavailable) {
            throw new IllegalStateException("Password verification is unavailable.", unavailable);
        }
    }
}
