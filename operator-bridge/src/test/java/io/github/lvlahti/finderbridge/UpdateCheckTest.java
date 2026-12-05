package io.github.lvlahti.finderbridge;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class UpdateCheckTest {
    @Test
    void picksNewestNumericVersionForThisPluginAndIgnoresDraftsAndUnrelatedTags() {
        String releases = """
                [
                  {"draft":false,"tag_name":"bridge-v1.9.0"},
                  {"draft":false,"tag_name":"bridge-v1.10.0"},
                  {"draft":true,"tag_name":"bridge-v99.0.0"},
                  {"draft":false,"tag_name":"bridge-v99.0.0-preview.1"},
                  {"draft":false,"tag_name":"v99.0.0"}
                ]
                """;
        assertEquals("bridge-v1.10.0", UpdateCheck.latestTag(releases, "bridge-"));
    }
}
