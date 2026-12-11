package dev.harness.notes;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Long scrolling content, a touch-consuming banner over two buttons, and a validated email form at the end. */
public class HelpActivity extends Activity {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout col = new LinearLayout(this); col.setOrientation(LinearLayout.VERTICAL); col.setPadding(48, 320, 48, 48);
        Button hidden = new Button(this); hidden.setId(R.id.hidden_link); hidden.setText("Hidden link"); hidden.setOnClickListener(v -> Base.gt("HIDDEN")); col.addView(hidden);
        Button tips = new Button(this); tips.setId(R.id.show_tips); tips.setText("Show tips"); tips.setOnClickListener(v -> Base.gt("TIPS")); col.addView(tips);
        for (int i = 1; i <= 60; i++) { TextView q = new TextView(this); q.setId(R.id.faq_item); q.setText("Question " + i + ": how notes are kept"); q.setTextSize(18); q.setPadding(0, 24, 0, 24); col.addView(q); }
        EditText email = new EditText(this); email.setId(R.id.support_email); email.setHint("Email"); email.setSingleLine(); col.addView(email);
        TextView status = new TextView(this); status.setId(R.id.support_status); status.setVisibility(View.GONE); col.addView(status);
        Button send = new Button(this); send.setId(R.id.support_send); send.setText("Send"); col.addView(send);
        send.setOnClickListener(v -> {
            boolean ok = email.getText().toString().matches("[^@\\s]+@[^@\\s]+\\.[A-Za-z]{2,}");
            status.setText(ok ? "Support request sent" : "Enter a valid email address"); status.setVisibility(View.VISIBLE);
            Base.gt(ok ? "SUPPORT_SENT" : "SUPPORT_REJECTED");
        });
        ScrollView sv = new ScrollView(this); sv.setId(R.id.help_scroll); sv.addView(col);
        // A banner drawn over the top of the content that consumes touches: "Show tips" is partly under it, "Hidden link" fully.
        TextView banner = new TextView(this); banner.setId(R.id.help_banner); banner.setText("Tip: scroll down to contact support");
        banner.setBackgroundColor(0xFFFFF59D); banner.setGravity(Gravity.BOTTOM); banner.setPadding(48, 0, 48, 24); banner.setClickable(true);
        FrameLayout root = new FrameLayout(this); root.addView(sv);
        root.addView(banner, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, 0));
        setContentView(root);
        // banner height, measured after layout so it holds on any density: all of "Hidden link" and the top half of "Show tips"
        root.post(() -> { FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) banner.getLayoutParams();
            lp.height = tips.getTop() + tips.getHeight() / 2; banner.setLayoutParams(lp); });
    }
    @Override protected void onResume() { super.onResume(); Base.gt("screen HelpActivity"); }
}
