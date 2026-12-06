package io.github.lvlahti.finderbridge;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

final class PvpJailRulesTest {
    @Test
    void keepsIndependentJailsAndPrioritizesPermanentSentenceAtTheThreshold() {
        var settings = new PvpJailRules.Settings(true, "short", 7, true, "permanent", 5);
        var restored = PvpJailRules.Settings.parse(settings.json());
        assertEquals(settings, restored);
        assertEquals(new PvpJailRules.Sentence("short", 7), restored.sentence(1));
        assertEquals(new PvpJailRules.Sentence("short", 7), restored.sentence(4));
        assertEquals(new PvpJailRules.Sentence("permanent", 0), restored.sentence(5));
        assertEquals(new PvpJailRules.Sentence("permanent", 0), restored.sentence(6));
    }

    @Test
    void leavesKillsBelowTheThresholdUnpunishedWhenTimedRuleIsOff() {
        var permanent = new PvpJailRules.Settings(false, "", 10, true, "permanent", 5);
        assertNull(permanent.sentence(4));
        assertEquals(new PvpJailRules.Sentence("permanent", 0), permanent.sentence(5));
        var disabled = new PvpJailRules.Settings(false, "", 10, false, "", 5);
        assertNull(disabled.sentence(100));
    }
}
