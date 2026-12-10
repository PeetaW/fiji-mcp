package com.fiji.mcp.bridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import ij.IJ;
import org.java_websocket.WebSocket;
import org.java_websocket.drafts.Draft;
import org.java_websocket.drafts.Draft_6455;
import org.java_websocket.exceptions.InvalidDataException;
import org.java_websocket.exceptions.InvalidHandshakeException;
import org.java_websocket.framing.CloseFrame;
import org.java_websocket.handshake.ClientHandshake;
import org.java_websocket.handshake.ServerHandshakeBuilder;
import org.java_websocket.handshake.Handshakedata;
import org.java_websocket.server.WebSocketServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.ByteBuffer;
import java.nio.channels.SelectionKey;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardOpenOption;
import java.util.Collections;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

public class BridgeWebSocketServer extends WebSocketServer {
    private static final int MAX_MESSAGE = 256 * 1024;
    private static final int MAX_SOCKETS = 8;
    private final ResearchSession session;
    private final RequestHandler handler;
    private final AtomicReference<WebSocket> client = new AtomicReference<>();
    private final ThreadPoolExecutor executor = new ThreadPoolExecutor(
            4, 4, 0L, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(16), task -> {
                Thread thread = new Thread(task, "fiji-mcp-request");
                thread.setDaemon(true);
                return thread;
            });

    public BridgeWebSocketServer(ResearchSession session, RequestHandler handler) {
        super(new InetSocketAddress(ResearchSession.HOST, session.port), 2,
                Collections.singletonList(new LimitedDraft()));
        this.session = session;
        this.handler = handler;
        setMaxPendingConnections(MAX_SOCKETS);
        setConnectionLostTimeout(30);
        setDaemon(true);
    }

    @Override
    protected boolean onConnect(SelectionKey key) {
        // Include accepted sockets that have yet to complete the HTTP upgrade.
        return key.selector().keys().size() <= MAX_SOCKETS;
    }

    @Override
    public ServerHandshakeBuilder onWebsocketHandshakeReceivedAsServer(
            WebSocket conn, Draft draft, ClientHandshake handshake)
            throws InvalidDataException {
        if (handshake.hasFieldValue("Origin")
                || !(ResearchSession.HOST + ":" + session.port).equals(handshake.getFieldValue("Host"))
                || !"/".equals(handshake.getResourceDescriptor())
                || !session.authenticates(handshake.getFieldValue("Authorization"))) {
            throw new InvalidDataException(CloseFrame.POLICY_VALIDATION, "Upgrade rejected");
        }
        ServerHandshakeBuilder response = super.onWebsocketHandshakeReceivedAsServer(conn, draft, handshake);
        if (!client.compareAndSet(null, conn)) {
            throw new InvalidDataException(CloseFrame.POLICY_VALIDATION, "A bridge client is already connected");
        }
        return response;
    }

    @Override
    public void onOpen(WebSocket conn, ClientHandshake handshake) {
        // The authenticated handshake already reserved the client slot.
    }

    @Override
    public void onClose(WebSocket conn, int code, String reason, boolean remote) {
        client.compareAndSet(conn, null);
    }

    @Override
    public void onMessage(WebSocket conn, ByteBuffer message) {
        conn.close(CloseFrame.REFUSE, "Send a JSON text request");
    }

    @Override
    public void onMessage(WebSocket conn, String message) {
        if (client.get() != conn) return;
        if (message.length() > MAX_MESSAGE) {
            conn.close(CloseFrame.TOOBIG, "Request too large");
            return;
        }
        try {
            executor.execute(() -> handleMessage(conn, message));
        } catch (RejectedExecutionException e) {
            conn.close(CloseFrame.TRY_AGAIN_LATER, "Request queue is full");
        }
    }

    private void handleMessage(WebSocket conn, String message) {
        if (!conn.isOpen() || client.get() != conn) return;
        String id = null;
        try {
            JsonObject request = JsonParser.parseString(message).getAsJsonObject();
            id = request.get("id").getAsString();
            if (id.length() > 128) {
                conn.close(CloseFrame.POLICY_VALIDATION, "Invalid request ID");
                return;
            }
            String action = request.get("action").getAsString();
            JsonObject params = request.has("params") ? request.getAsJsonObject("params") : new JsonObject();
            sendResponse(conn, id, handler.handle(action, params));
        } catch (Exception | StackOverflowError e) {
            if (id == null) {
                conn.close(CloseFrame.POLICY_VALIDATION, "Invalid request");
            } else {
                sendError(conn, id, e.getMessage(), e.getClass().getSimpleName());
            }
        }
    }

    @Override
    public void onError(WebSocket conn, Exception ex) {
        // Parser exceptions may contain arbitrary client input. Never log request headers.
        IJ.log("[fiji-mcp] WebSocket error: " + ex.getClass().getSimpleName());
    }

    @Override
    public void onStart() {
        try {
            Files.write(session.workspace.resolve(".bridge-ready"),
                    ResearchSession.PROTOCOL_VERSION.getBytes(StandardCharsets.US_ASCII), StandardOpenOption.CREATE_NEW);
        } catch (IOException e) {
            throw new IllegalStateException("Could not publish bridge readiness", e);
        }
        IJ.log("[fiji-mcp] WebSocket listening on " + ResearchSession.HOST + ":" + getPort());
    }

    public void broadcastEvent(String eventJson) {
        WebSocket connection = client.get();
        // The event stream is supplemental. Drop an event under backpressure.
        if (connection != null && connection.isOpen() && !connection.hasBufferedData()) connection.send(eventJson);
    }

    private static final class LimitedDraft extends Draft_6455 {
        LimitedDraft() {
            super(Collections.emptyList(), MAX_MESSAGE);
        }

        @Override
        public Handshakedata translateHandshake(ByteBuffer bytes) throws InvalidHandshakeException {
            if (bytes.remaining() > 8192) throw new InvalidHandshakeException("Upgrade header exceeds 8192 bytes");
            return super.translateHandshake(bytes);
        }

        @Override
        public Draft copyInstance() {
            return new LimitedDraft();
        }
    }

    private void sendResponse(WebSocket conn, String id, JsonObject result) {
        JsonObject resp = baseResponse(id, "ok");
        resp.add("result", result);
        if (conn.isOpen()) conn.send(resp.toString());
    }

    private void sendError(WebSocket conn, String id, String message, String type) {
        JsonObject resp = baseResponse(id, "error");
        JsonObject error = new JsonObject();
        error.addProperty("message", message);
        error.addProperty("type", type);
        resp.add("error", error);
        if (conn.isOpen()) conn.send(resp.toString());
    }

    private JsonObject baseResponse(String id, String status) {
        JsonObject resp = new JsonObject();
        resp.addProperty("id", id);
        resp.addProperty("type", "response");
        resp.addProperty("status", status);
        return resp;
    }
}

