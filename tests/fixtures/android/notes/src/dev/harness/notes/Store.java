package dev.harness.notes;

import android.content.SharedPreferences;

/** Notes persisted in SharedPreferences as "title\u0001body" entries separated by \u0002. */
final class Store {
    static String[] list(SharedPreferences p) { String s = p.getString("notes", ""); return s.isEmpty() ? new String[0] : s.split("\u0002"); }
    static String title(String n) { return n.split("\u0001", -1)[0]; }
    static String body(String n) { String[] x = n.split("\u0001", -1); return x.length > 1 ? x[1] : ""; }
    static void add(SharedPreferences p, String title, String body) {
        String s = p.getString("notes", ""); p.edit().putString("notes", (s.isEmpty() ? "" : s + "\u0002") + title + "\u0001" + body).commit();
    }
    static void remove(SharedPreferences p, int i) {
        String[] n = list(p); StringBuilder b = new StringBuilder();
        for (int k = 0; k < n.length; k++) if (k != i) b.append(b.length() == 0 ? "" : "\u0002").append(n[k]);
        p.edit().putString("notes", b.toString()).commit();
    }
}
