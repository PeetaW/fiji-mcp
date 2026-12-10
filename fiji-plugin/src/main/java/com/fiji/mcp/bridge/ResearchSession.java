package com.fiji.mcp.bridge;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Base64;

/** Settings shared with the dedicated launcher. No defaults permit standalone startup. */
public final class ResearchSession {
    public static final String HOST = "127.0.0.1";
    public static final String PROTOCOL_VERSION = "research-1";

    public final int port;
    public final Path workspace;
    private final String authorization;

    private ResearchSession(int port, String token, Path workspace) {
        this.port = port;
        this.workspace = workspace;
        this.authorization = "Bearer " + token;
    }

    public static ResearchSession fromEnvironment() throws IOException {
        String token = System.getenv("FIJI_MCP_TOKEN");
        if (token == null || !token.matches("[A-Za-z0-9_-]{43}")) {
            throw new IOException("A launcher-generated FIJI_MCP_TOKEN is required");
        }
        byte[] decoded = Base64.getUrlDecoder().decode(token);
        if (!Base64.getUrlEncoder().withoutPadding().encodeToString(decoded).equals(token)) {
            throw new IOException("Invalid FIJI_MCP_TOKEN encoding");
        }
        String portText = System.getenv("FIJI_MCP_PORT");
        if (portText == null || !portText.matches("[0-9]{1,5}")) {
            throw new IOException("FIJI_MCP_PORT is required");
        }
        int port = Integer.parseInt(portText);
        if (port < 1 || port > 65535) {
            throw new IOException("FIJI_MCP_PORT is outside the valid range");
        }
        String directory = System.getenv("FIJI_MCP_WORKSPACE");
        if (directory == null || directory.isEmpty()) {
            throw new IOException("FIJI_MCP_WORKSPACE is required");
        }
        Path workspace = Paths.get(directory).normalize();
        if (!workspace.isAbsolute() || !Files.isDirectory(workspace, LinkOption.NOFOLLOW_LINKS)
                || !workspace.toRealPath().equals(workspace)) {
            throw new IOException("FIJI_MCP_WORKSPACE must be an existing absolute directory without links");
        }
        return new ResearchSession(port, token, workspace);
    }

    public boolean authenticates(String header) {
        // Token length is fixed. Once the length matches, compare every character.
        if (header == null || header.length() != authorization.length()) return false;
        int difference = 0;
        for (int i = 0; i < authorization.length(); i++) {
            difference |= header.charAt(i) ^ authorization.charAt(i);
        }
        return difference == 0;
    }

    public Path existingFile(String filename) throws IOException {
        Path file = withinWorkspace(filename);
        if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS) || !file.toRealPath().equals(file)) {
            throw new IOException("Input must be a regular, non-linked file in the session workspace");
        }
        return file;
    }

    public Path reserveOutput(String filename) throws IOException {
        return Files.createFile(withinWorkspace(filename));
    }

    public Path temporaryOutput(String prefix, String extension) throws IOException {
        if (!workspace.toRealPath().equals(workspace)) {
            throw new IOException("Workspace must stay in its original location");
        }
        return Files.createTempFile(workspace, prefix, extension);
    }

    private Path withinWorkspace(String filename) throws IOException {
        Path file = workspace.resolve(filename).normalize();
        if (!file.startsWith(workspace) || file.equals(workspace)) {
            throw new IOException("Path must be within the session workspace");
        }
        // Windows alternate data streams can exist without appearing as directory entries.
        for (Path component : workspace.relativize(file)) {
            if (component.toString().contains(":")) throw new IOException("Alternate data streams are not supported");
        }
        Path parent = file.getParent();
        if (!Files.isDirectory(parent, LinkOption.NOFOLLOW_LINKS) || !parent.toRealPath().equals(parent)) {
            throw new IOException("Parent must be an existing directory without links");
        }
        return file;
    }
}

