package dev.harness.notes;

import android.app.AlertDialog;
import android.os.Bundle;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.Switch;
import android.widget.TextView;

public class SettingsActivity extends Base {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        Switch dark = new Switch(this); dark.setId(R.id.dark_mode); dark.setText("Dark mode"); dark.setChecked(prefs().getBoolean("dark", false)); root.addView(dark);
        dark.setOnCheckedChangeListener((v, on) -> { prefs().edit().putBoolean("dark", on).commit(); gt("DARK " + on); recreate(); });
        Switch pin = new Switch(this); pin.setId(R.id.require_pin); pin.setText("Require PIN"); root.addView(pin);
        EditText input = new EditText(this); input.setId(R.id.pin_input); input.setHint("PIN"); input.setSingleLine(); root.addView(input);
        Button set = button(R.id.set_pin, "Set PIN", null);
        TextView error = text(R.id.pin_error, "PIN must be 4 digits");
        TextView status = text(R.id.pin_status, "PIN saved");
        // rule: the PIN field and its button are shown only while Require PIN is on
        Runnable sync = () -> { int v = pin.isChecked() ? View.VISIBLE : View.GONE; input.setVisibility(v); set.setVisibility(v); if (!pin.isChecked()) { error.setVisibility(View.GONE); status.setVisibility(View.GONE); } };
        error.setVisibility(View.GONE); status.setVisibility(View.GONE); sync.run();
        pin.setOnCheckedChangeListener((v, on) -> { gt("PIN_REQUIRED " + on); sync.run(); });
        set.setOnClickListener(v -> {
            boolean ok = input.getText().toString().matches("\\d{4}");
            error.setVisibility(ok ? View.GONE : View.VISIBLE); status.setVisibility(ok ? View.VISIBLE : View.GONE);
            gt(ok ? "PIN_SET" : "PIN_REJECTED");
        });
        button(R.id.open_about, "About", v -> open(AboutActivity.class));
        button(R.id.open_help, "Help", v -> open(HelpActivity.class));
        button(R.id.reset, "Reset all data", v -> new AlertDialog.Builder(this).setTitle("Erase every note?")
            .setPositiveButton("Erase", (d, w) -> { prefs().edit().clear().commit(); gt("RESET"); }).setNegativeButton("Cancel", null).show());
    }
}
