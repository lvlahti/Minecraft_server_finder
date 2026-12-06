package io.github.lvlahti.finderbridge;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;

final class DimensionAccessTest {
    @Test
    void closedDimensionAllowsOnlyListedNamesUuidsOrGroups() {
        UUID listed = UUID.randomUUID();
        UUID visitor = UUID.randomUUID();
        var closed = new DimensionAccess.Rule(false, Set.of(listed.toString(), "alex"), Set.of("builders"));
        assertTrue(closed.admits(listed, "Someone", Set.of()));
        assertTrue(closed.admits(visitor, "Alex", Set.of()));
        assertTrue(closed.admits(visitor, "Someone", Set.of("default", "builders")));
        assertFalse(closed.admits(visitor, "Someone", Set.of("default")));
        assertTrue(new DimensionAccess.Rule(true, Set.of(), Set.of()).admits(visitor, "Someone", Set.of()));
    }
}
