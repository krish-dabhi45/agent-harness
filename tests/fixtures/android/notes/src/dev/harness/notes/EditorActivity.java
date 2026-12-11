package dev.harness.notes;

import android.os.Bundle;
import android.text.Editable;
import android.text.TextWatcher;
import android.widget.Button;
import android.widget.EditText;

public class EditorActivity extends Base {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        EditText title = new EditText(this); title.setId(R.id.title_input); title.setHint("Title"); title.setSingleLine(); root.addView(title);
        EditText body = new EditText(this); body.setId(R.id.body_input); body.setHint("Body"); root.addView(body);
        Button save = button(R.id.save, "Save", v -> { Store.add(prefs(), title.getText().toString().trim(), body.getText().toString()); gt("CREATE " + title.getText()); finish(); });
        save.setEnabled(false); // rule: Save is enabled only when the title is not blank
        title.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int c, int d) {}
            public void onTextChanged(CharSequence s, int a, int c, int d) {}
            public void afterTextChanged(Editable e) { save.setEnabled(e.toString().trim().length() > 0); }
        });
        button(R.id.cancel, "Cancel", v -> finish());
    }
}
