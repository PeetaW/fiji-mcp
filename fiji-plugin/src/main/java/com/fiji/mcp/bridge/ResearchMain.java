package com.fiji.mcp.bridge;

import java.io.InputStream;
import org.scijava.Context;
import org.scijava.event.EventService;
import org.scijava.script.ScriptService;
import org.scijava.ui.UIService;

/** Dedicated Fiji entry point. Run only from the parent that owns this session. */
public final class ResearchMain {
    private ResearchMain() { }

    public static void main(String[] args) throws Exception {
        ResearchSession.fromEnvironment();
        final InputStream supervisor = System.in;
        Thread watcher = new Thread(() -> {
            try {
                while (supervisor.read() != -1) { /* parent holds the pipe */ }
            } catch (java.io.IOException ignored) {
                // A broken pipe is equivalent to the parent exiting.
            }
            System.exit(0);
        }, "fiji-mcp-parent");
        watcher.setDaemon(true);
        watcher.start();
        // ImageJ2 is supplied by the portable application, not embedded in the bridge.
        Class<?> gateway = Class.forName("net.imagej.ImageJ");
        Object imageJ = gateway.getConstructor().newInstance();
        Context context = (Context) gateway.getMethod("getContext").invoke(imageJ);
        context.service(UIService.class).showUI();
        if (BridgeBootstrap.start(context.service(EventService.class),
                                  context.service(ScriptService.class)) == null) {
            System.exit(2);
        }
    }
}
