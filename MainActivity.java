package org.pidream.pichord;
import android.app.Activity;
import android.os.Bundle;
import android.webkit.*;
import java.io.InputStream;
import java.util.Collections;
public class MainActivity extends Activity {
    private WebView web;
    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        web = new WebView(this);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setMediaPlaybackRequiresUserGesture(false);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.setWebViewClient(new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                android.net.Uri u = req.getUrl();
                if (!"https".equals(u.getScheme()) || !"pichord.local".equals(u.getHost()))
                    return new WebResourceResponse("text/plain","UTF-8",null);
                String path = u.getPath();
                if (path == null || path.equals("/")) path = "/index.html";
                if (path.contains("..")) return new WebResourceResponse("text/plain","UTF-8",null);
                String mime = path.endsWith(".js") ? "application/javascript" : path.endsWith(".html") ? "text/html" : "text/plain";
                try {
                    InputStream in = getAssets().open(path.substring(1));
                    return new WebResourceResponse(mime,"UTF-8",in);
                } catch (Exception e) { return new WebResourceResponse("text/plain","UTF-8",null); }
            }
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) { return true; }
        });
        setContentView(web);
        web.loadUrl("https://pichord.local/index.html");
    }
    @Override protected void onPause() {
        if (web != null) web.evaluateJavascript("if(window.silence) window.silence()", null);
        super.onPause();
    }
    @Override protected void onDestroy() { if (web != null) { web.destroy(); web=null; } super.onDestroy(); }
}
