package com.fiji.mcp.bridge;

import com.google.gson.JsonObject;
import org.java_websocket.client.WebSocketClient;
import org.java_websocket.handshake.ServerHandshake;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.ConnectException;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Collections;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Run with the bridge classes, Fiji jars and dedicated launcher environment. */
public final class BridgeHandshakeSmoke {
    public static void main(String[] args) throws Exception {
        checkExecutionCancellation();
        ResearchSession session = ResearchSession.fromEnvironment();
        String auth = "Bearer " + System.getenv("FIJI_MCP_TOKEN");
        String host = ResearchSession.HOST + ":" + session.port;
        CountDownLatch started = new CountDownLatch(1);
        RequestHandler handler = new RequestHandler(null, null, new EventEmitter(), null);
        BridgeWebSocketServer server = new BridgeWebSocketServer(session, handler) {
            @Override public void onError(org.java_websocket.WebSocket socket, Exception error) {
                error.printStackTrace();
            }
            @Override public void onStart() {
                super.onStart();
                started.countDown();
            }
        };
        server.start();
        try {
            check(started.await(30, TimeUnit.SECONDS), "Bridge start timed out");
            check(ResearchSession.PROTOCOL_VERSION.equals(new String(Files.readAllBytes(
                    session.workspace.resolve(".bridge-ready")), StandardCharsets.US_ASCII)), "Readiness marker mismatch");
            check(server.getAddress().getAddress().equals(InetAddress.getByName(ResearchSession.HOST)), "Bind address must be IPv4 loopback");
            for (NetworkInterface network : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                for (InetAddress addr : Collections.list(network.getInetAddresses())) {
                    if (addr.getAddress().length != 4 || addr.isLoopbackAddress()) continue;
                    try (Socket socket = new Socket()) {
                        socket.connect(new InetSocketAddress(addr, session.port), 1000);
                        throw new AssertionError("Bridge accepted a non-loopback connection");
                    } catch (ConnectException | SocketTimeoutException expected) {
                        // Either host refusal or the local firewall kept this socket from connecting.
                    }
                }
            }
            expectReject(session, host, null, null);
            expectReject(session, host, "Bearer invalid", null);
            expectReject(session, host, auth, "https://example.invalid");
            expectReject(session, host, auth, "");
            expectReject(session, "localhost:" + session.port, auth, null);
            check(server.getConnections().isEmpty(), "A rejected client joined the event audience");

            ArrayBlockingQueue<String> messages = new ArrayBlockingQueue<>(4);
            WebSocketClient first = authenticatedClient(host, auth, messages);
            try {
                check(first.connectBlocking(5, TimeUnit.SECONDS), "Authenticated client failed to connect");
                first.send("{\"id\":\"test\",\"action\":\"status\"}");
                String result = messages.poll(5, TimeUnit.SECONDS);
                check(result != null && result.contains("\"protocol_version\":\"research-1\""), "Status response missing protocol version");
                expectReject(session, host, auth, null);
                server.broadcastEvent("{\"type\":\"event\",\"event\":\"test\"}");
                String event = messages.poll(5, TimeUnit.SECONDS);
                check(event != null && event.contains("\"event\":\"test\""), "Authenticated client did not receive event");
            } finally {
                first.closeBlocking();
            }
            WebSocketClient replacement = authenticatedClient(host, auth, messages);
            try {
                check(replacement.connectBlocking(5, TimeUnit.SECONDS), "Authenticated reconnection rejected");
            } finally {
                replacement.closeBlocking();
            }
            System.out.println("Bridge handshake smoke checks passed.");
        } finally {
            server.stop(1000);
            Files.deleteIfExists(session.workspace.resolve(".bridge-ready"));
        }
    }

    private static void checkExecutionCancellation() throws Exception {
        ExecutionReporter reporter = new ExecutionReporter(() -> "", () -> null, null);
        try {
            CountDownLatch entered = new CountDownLatch(1);
            JsonObject started = reporter.runReported("macro", 0, 5, () -> {
                entered.countDown();
                Thread.sleep(30_000);
                return null;
            });
            check(entered.await(5, TimeUnit.SECONDS), "Execution worker failed to start");
            String id = started.get("execution_id").getAsString();
            check(reporter.kill(id).get("killed").getAsBoolean(), "Kill request failed");
            JsonObject killed = reporter.waitFor(id, 2);
            check("completed".equals(killed.get("status").getAsString()) && !killed.get("error").isJsonNull(),
                    "Killed execution did not reach a terminal error");
            JsonObject timed = reporter.runReported("macro", 4, 1, () -> {
                Thread.sleep(30_000);
                return null;
            });
            check("completed".equals(timed.get("status").getAsString()) && !timed.get("error").isJsonNull(),
                    "Hard timeout did not reach a terminal error");
            JsonObject next = reporter.runReported("macro", 4, 5, () -> "ready");
            check("ready".equals(next.get("value").getAsString()), "Execution did not recover after cancellation");
        } finally {
            reporter.shutdown();
        }
    }

    private static void expectReject(ResearchSession session, String host, String auth, String origin) throws Exception {
        try (Socket socket = new Socket(ResearchSession.HOST, session.port)) {
            socket.setSoTimeout(3000);
            String request = "GET / HTTP/1.1\r\nHost: " + host + "\r\nUpgrade: websocket\r\n"
                    + "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n"
                    + (auth == null ? "" : "Authorization: " + auth + "\r\n")
                    + (origin == null ? "" : "Origin: " + origin + "\r\n") + "\r\n";
            socket.getOutputStream().write(request.getBytes(StandardCharsets.US_ASCII));
            BufferedReader input = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.US_ASCII));
            String status = input.readLine();
            check(status == null || !status.contains(" 101 "), "Rejected request received a WebSocket upgrade");
        }
    }

    private static WebSocketClient authenticatedClient(String host, String auth, ArrayBlockingQueue<String> messages) throws Exception {
        return new WebSocketClient(new URI("ws://" + host + "/"), Collections.singletonMap("Authorization", auth)) {
            @Override public void onOpen(ServerHandshake handshake) { }
            @Override public void onClose(int code, String reason, boolean remote) { }
            @Override public void onError(Exception error) { }
            @Override public void onMessage(String message) { messages.offer(message); }
        };
    }

    private static void check(boolean condition, String failure) {
        if (!condition) throw new AssertionError(failure);
    }
}



