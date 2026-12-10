package com.fiji.mcp.bridge;

import java.util.Map;
import java.util.HashMap;
import java.util.prefs.AbstractPreferences;
import java.util.prefs.Preferences;
import java.util.prefs.PreferencesFactory;

/** Volatile preferences for the dedicated Fiji JVM. Never read/write Windows Registry preferences. */
public final class SessionPreferences implements PreferencesFactory {
    private final Preferences machine = new Node(null, "");
    private final Preferences user = new Node(null, "");
    public Preferences systemRoot() { return machine; }
    public Preferences userRoot() { return user; }

    private static final class Node extends AbstractPreferences {
        private final Map<String, String> values = new HashMap<>();
        private final Map<String, Node> children = new HashMap<>();
        Node(Node parent, String name) { super(parent, name); }
        protected void putSpi(String key, String value) { values.put(key, value); }
        protected String getSpi(String key) { return values.get(key); }
        protected void removeSpi(String key) { values.remove(key); }
        protected void removeNodeSpi() {
            if (parent() != null) ((Node)parent()).children.remove(name());
        }
        protected String[] keysSpi() { return values.keySet().toArray(new String[0]); }
        protected String[] childrenNamesSpi() { return children.keySet().toArray(new String[0]); }
        protected AbstractPreferences childSpi(String name) {
            return children.computeIfAbsent(name, key -> new Node(this, key));
        }
        protected void syncSpi() { }
        protected void flushSpi() { }
    }
}
