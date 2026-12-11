package dev.harness.notes;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Shared helpers. Every user-visible effect is logged under tag FixtureGT: the audit's independent record of what was done. */
abstract class Base extends Activity {
    LinearLayout root;
    SharedPreferences prefs() { return getSharedPreferences("notes", MODE_PRIVATE); }
    static void gt(String event) { Log.i("FixtureGT", event); }
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL); root.setPadding(48, 320, 48, 48); // below the action bar (edge-to-edge on targetSdk 35)
        ScrollView sv = new ScrollView(this); sv.addView(root); setContentView(sv);
        if (prefs().getBoolean("dark", false)) sv.setBackgroundColor(0xFF202124);
    }
    @Override protected void onResume() { super.onResume(); gt("screen " + getClass().getSimpleName()); }
    TextView text(int id, String s) { TextView t = new TextView(this); t.setId(id); t.setText(s); t.setTextSize(18); t.setPadding(0, 16, 0, 16); root.addView(t); return t; }
    Button button(int id, String s, View.OnClickListener l) { Button x = new Button(this); x.setId(id); x.setText(s); x.setOnClickListener(l); root.addView(x); return x; }
    void open(Class<?> c) { startActivity(new Intent(this, c)); }
}
