package dev.harness.notes;

import android.app.AlertDialog;
import android.os.Bundle;

public class DetailActivity extends Base {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        int i = getIntent().getIntExtra("i", -1);
        String[] notes = Store.list(prefs());
        if (i < 0 || i >= notes.length) { finish(); return; }
        text(R.id.detail_title, Store.title(notes[i]));
        text(R.id.detail_body, Store.body(notes[i]).isEmpty() ? "(no body)" : Store.body(notes[i]));
        button(R.id.delete, "Delete", v -> new AlertDialog.Builder(this).setTitle("Delete this note?")
            .setPositiveButton("Delete", (d, w) -> { Store.remove(prefs(), i); gt("DELETE " + Store.title(notes[i])); finish(); })
            .setNegativeButton("Cancel", null).show());
    }
}
