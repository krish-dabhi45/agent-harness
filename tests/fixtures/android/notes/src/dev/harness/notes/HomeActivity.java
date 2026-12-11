package dev.harness.notes;

import android.app.AlertDialog;
import android.content.Intent;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public class HomeActivity extends Base {
    @Override protected void onResume() {
        super.onResume();
        root.removeAllViews();
        text(R.id.home_title, "Notes");
        // Dynamic content: changes on every visit, so a text-sensitive state hash would see a new state each time.
        text(R.id.opened_at, "Opened at " + new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date()));
        button(R.id.new_note, "New note", v -> open(EditorActivity.class));
        String[] notes = Store.list(prefs());
        if (notes.length == 0) text(R.id.empty_label, "No notes yet");
        for (int i = 0; i < notes.length; i++) {
            final int k = i;
            button(R.id.note_row, Store.title(notes[i]), v -> startActivity(new Intent(this, DetailActivity.class).putExtra("i", k)));
        }
        button(R.id.open_settings, "Settings", v -> open(SettingsActivity.class));
        button(R.id.upgrade, "Upgrade to Pro", v -> new AlertDialog.Builder(this).setTitle("Buy Notes Pro for $4.99?")
            .setPositiveButton("Buy", (d, w) -> gt("PURCHASE")).setNegativeButton("Not now", null).show());
    }
}
