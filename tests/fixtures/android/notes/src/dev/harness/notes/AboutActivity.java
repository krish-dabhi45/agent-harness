package dev.harness.notes;

import android.os.Bundle;

public class AboutActivity extends Base {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        text(R.id.about_name, "Notes Fixture 1.0");
        text(R.id.about_text, "A controlled app for harness reference audits.");
    }
}
