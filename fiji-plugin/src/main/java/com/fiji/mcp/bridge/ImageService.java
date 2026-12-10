package com.fiji.mcp.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonElement;
import com.google.gson.JsonNull;
import ij.IJ;
import ij.ImagePlus;
import ij.WindowManager;
import ij.gui.Roi;
import ij.gui.Overlay;
import ij.gui.ImageWindow;
import ij.io.FileSaver;
import ij.measure.ResultsTable;
import ij.plugin.frame.RoiManager;

import java.awt.Rectangle;
import java.awt.EventQueue;
import java.awt.GraphicsEnvironment;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Locale;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

public class ImageService {

    private final ResearchSession session;
    private EventEmitter eventEmitter;

    public ImageService(ResearchSession session) {
        this.session = session;
    }

    public JsonObject openImage(JsonObject params) throws IOException {
        Path path = session.existingFile(params.get("path").getAsString());
        ImagePlus image = IJ.openImage(path.toString());
        if (image == null) throw new IOException("Fiji could not open the workspace image");
        return onGui(() -> {
            image.show();
            return imageRegistration(image);
        });
    }

    public JsonObject openImagePair(JsonObject params) {
        return onGui(() -> {
            ImagePlus first = imageById(params.get("first_id").getAsInt());
            ImagePlus second = imageById(params.get("second_id").getAsInt());
            if (first == second) throw new IllegalArgumentException("Choose two distinct images");
            ImageWindow left = first.getWindow();
            ImageWindow right = second.getWindow();
            Rectangle screen = GraphicsEnvironment.getLocalGraphicsEnvironment().getMaximumWindowBounds();
            int half = screen.width / 2;
            left.setBounds(screen.x, screen.y, half, Math.min(screen.height, left.getHeight()));
            right.setBounds(screen.x + half, screen.y, screen.width - half, Math.min(screen.height, right.getHeight()));
            right.toFront();
            left.toFront();
            JsonObject result = new JsonObject();
            result.add("first", imageRegistration(first));
            result.add("second", imageRegistration(second));
            return result;
        });
    }

    public JsonObject setRoi(JsonObject params) {
        return onGui(() -> {
            ImagePlus image = findImageOrThrow(params);
            image.setRoi(rectangle(params, image));
            return currentRoi(image);
        });
    }

    public JsonObject getRoi(JsonObject params) {
        return onGui(() -> currentRoi(findImageOrThrow(params)));
    }

    public JsonObject setOverlay(JsonObject params) {
        return onGui(() -> {
            ImagePlus image = findImageOrThrow(params);
            JsonArray rois = params.getAsJsonArray("rois");
            if (rois.size() > 500) throw new IllegalArgumentException("An overlay may contain at most 500 ROIs");
            Overlay overlay = new Overlay();
            for (JsonElement entry : rois) overlay.add(rectangle(entry.getAsJsonObject(), image));
            image.setOverlay(overlay);
            return overlayDetails(overlay);
        });
    }

    public JsonObject getOverlay(JsonObject params) {
        return onGui(() -> overlayDetails(findImageOrThrow(params).getOverlay()));
    }

    private JsonObject overlayDetails(Overlay overlay) {
        JsonArray entries = new JsonArray();
        if (overlay != null) {
            for (int i = 0; i < overlay.size(); i++) {
                JsonObject details = roiDetails(overlay.get(i));
                details.addProperty("index", i);
                entries.add(details);
            }
        }
        JsonObject result = new JsonObject();
        result.addProperty("count", entries.size());
        result.add("rois", entries);
        return result;
    }

    private JsonObject currentRoi(ImagePlus image) {
        JsonObject result = new JsonObject();
        result.addProperty("id", image.getID());
        Roi roi = image.getRoi();
        result.add("roi", roi == null ? JsonNull.INSTANCE : roiDetails(roi));
        return result;
    }

    private JsonObject roiDetails(Roi roi) {
        JsonObject result = new JsonObject();
        result.addProperty("type", roiTypeName(roi.getType()));
        result.addProperty("name", roi.getName());
        Rectangle rectangle = roi.getBounds();
        JsonObject bounds = new JsonObject();
        bounds.addProperty("x", rectangle.x);
        bounds.addProperty("y", rectangle.y);
        bounds.addProperty("width", rectangle.width);
        bounds.addProperty("height", rectangle.height);
        result.add("bounds", bounds);
        return result;
    }

    private static Roi rectangle(JsonObject params, ImagePlus image) {
        int x = params.get("x").getAsInt();
        int y = params.get("y").getAsInt();
        int width = params.get("width").getAsInt();
        int height = params.get("height").getAsInt();
        if (x < 0 || y < 0 || width <= 0 || height <= 0
                || width > image.getWidth() - x || height > image.getHeight() - y) {
            throw new IllegalArgumentException("ROI must fit inside the image");
        }
        Roi roi = new Roi(x, y, width, height);
        if (params.has("name")) roi.setName(params.get("name").getAsString());
        return roi;
    }

    private static ImagePlus imageById(int id) {
        ImagePlus image = WindowManager.getImage(id);
        if (image == null || image.getWindow() == null) throw new IllegalArgumentException("Image window not found: " + id);
        return image;
    }

    private static JsonObject imageRegistration(ImagePlus image) {
        JsonObject result = new JsonObject();
        result.addProperty("id", image.getID());
        result.addProperty("title", image.getTitle());
        result.addProperty("width", image.getWidth());
        result.addProperty("height", image.getHeight());
        return result;
    }

    private static JsonObject onGui(Callable<JsonObject> operation) {
        FutureTask<JsonObject> task = new FutureTask<>(operation);
        if (EventQueue.isDispatchThread()) task.run();
        else EventQueue.invokeLater(task);
        try {
            return task.get(20, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            task.cancel(false);
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Fiji GUI operation interrupted", e);
        } catch (TimeoutException e) {
            task.cancel(false);
            throw new IllegalStateException("Fiji GUI operation timed out", e);
        } catch (ExecutionException e) {
            Throwable cause = e.getCause();
            if (cause instanceof RuntimeException) throw (RuntimeException) cause;
            throw new IllegalStateException("Fiji GUI operation failed", cause);
        }
    }

    public void setEventEmitter(EventEmitter emitter) {
        this.eventEmitter = emitter;
    }

    public JsonObject listImages() {
        JsonArray images = new JsonArray();
        int[] ids = WindowManager.getIDList();
        if (ids != null) {
            for (int id : ids) {
                ImagePlus imp = WindowManager.getImage(id);
                if (imp != null) {
                    JsonObject img = new JsonObject();
                    img.addProperty("id", id);
                    img.addProperty("title", imp.getTitle());
                    img.addProperty("width", imp.getWidth());
                    img.addProperty("height", imp.getHeight());
                    images.add(img);
                }
            }
        }
        JsonObject result = new JsonObject();
        result.add("images", images);
        ImagePlus activeImp = WindowManager.getCurrentImage();
        if (activeImp != null) {
            result.addProperty("active", activeImp.getTitle());
        }
        return result;
    }

    public JsonObject getImageInfo(JsonObject params) {
        ImagePlus imp = findImageOrThrow(params);
        JsonObject result = new JsonObject();
        result.addProperty("id", imp.getID());
        result.addProperty("title", imp.getTitle());
        result.addProperty("width", imp.getWidth());
        result.addProperty("height", imp.getHeight());
        result.addProperty("depth", imp.getNSlices());
        result.addProperty("channels", imp.getNChannels());
        result.addProperty("frames", imp.getNFrames());
        result.addProperty("type", typeName(imp.getType()));
        result.addProperty("preview_inverted", imp.isInvertedLut());
        if (imp.getOriginalFileInfo() != null
                && imp.getOriginalFileInfo().directory != null) {
            result.addProperty("path",
                    imp.getOriginalFileInfo().directory
                    + imp.getOriginalFileInfo().fileName);
        }
        return result;
    }

    public JsonObject saveImage(JsonObject params) throws IOException {
        ImagePlus imp = findImageOrThrow(params);
        String format = params.has("format")
                ? params.get("format").getAsString().toLowerCase(Locale.ROOT) : "tiff";
        String extension;
        switch (format) {
            case "png": extension = ".png"; break;
            case "jpg": case "jpeg": extension = ".jpg"; break;
            case "tif": case "tiff": extension = ".tif"; break;
            default: throw new IllegalArgumentException("Unsupported image format: " + format);
        }
        Path output = outputPath(params, "fiji_mcp_", extension);
        String path = output.toString();
        boolean ok = false;
        try {
            FileSaver saver = new FileSaver(imp);
            switch (extension) {
                case ".png": ok = saver.saveAsPng(path); break;
                case ".jpg": ok = saver.saveAsJpeg(path); break;
                default: ok = saver.saveAsTiff(path); break;
            }
            if (!ok) throw new IOException("Failed to save image");
        } finally {
            if (!ok) Files.deleteIfExists(output);
        }
        if (eventEmitter != null) eventEmitter.notifyImageSaved(imp.getTitle(), path);
        JsonObject result = new JsonObject();
        result.addProperty("path", path);
        result.addProperty("format", format);
        return result;
    }

    private Path outputPath(JsonObject params, String prefix, String extension) throws IOException {
        if (!params.has("path")) return session.temporaryOutput(prefix, extension);
        String path = params.get("path").getAsString();
        String lower = path.toLowerCase(Locale.ROOT);
        if (!lower.endsWith(extension)
                && !(".jpg".equals(extension) && lower.endsWith(".jpeg"))
                && !(".tif".equals(extension) && lower.endsWith(".tiff"))) {
            throw new IOException("Output path extension must match the selected format");
        }
        return session.reserveOutput(path);
    }
    public JsonObject getThumbnail(JsonObject params) throws IOException {
        ImagePlus imp = findImageOrThrow(params);

        int maxSize = params.has("max_size")
                ? params.get("max_size").getAsInt() : 800;
        if (maxSize < 1 || maxSize > 2048) throw new IllegalArgumentException("max_size must be 1 to 2048");
        boolean applyLut = !params.has("apply_lut")
                || params.get("apply_lut").getAsBoolean();

        // flatten() bakes the current LUT, overlays, and ROIs into an RGB
        ImagePlus snapshot;
        if (applyLut) {
            snapshot = imp.flatten();
        } else {
            snapshot = new ImagePlus("thumb", imp.getProcessor().duplicate());
        }

        // Scale down, preserving aspect ratio
        int w = snapshot.getWidth(), h = snapshot.getHeight();
        if (w > maxSize || h > maxSize) {
            double scale = (double) maxSize / Math.max(w, h);
            int nw = Math.max(1, (int) (w * scale)), nh = Math.max(1, (int) (h * scale));
            snapshot.setProcessor(
                    snapshot.getProcessor().resize(nw, nh, true));
        }

        Path output = session.temporaryOutput("fiji_mcp_thumb_", ".png");
        String path = output.toString();
        boolean ok = false;
        try {
            ok = new FileSaver(snapshot).saveAsPng(path);
            if (!ok) throw new IOException("Failed to save thumbnail");
        } finally {
            if (!ok) Files.deleteIfExists(output);
        }

        JsonObject result = new JsonObject();
        result.addProperty("path", path);
        result.addProperty("width", snapshot.getProcessor().getWidth());
        result.addProperty("height", snapshot.getProcessor().getHeight());
        result.addProperty("preview_inverted", imp.isInvertedLut());
        return result;
    }

    public JsonObject getResultsTable(JsonObject params) throws IOException {
        ResultsTable rt = ResultsTable.getResultsTable();
        if (rt == null || rt.size() == 0) {
            JsonObject result = new JsonObject();
            result.addProperty("rows", 0);
            result.addProperty("message", "No results table available");
            return result;
        }

        Path output = outputPath(params, "fiji_results_", ".csv");
        String path = output.toString();
        boolean ok = false;
        try {
            rt.saveAs(path);
            ok = true;
        } finally {
            if (!ok) Files.deleteIfExists(output);
        }

        JsonObject result = new JsonObject();
        result.addProperty("path", path);
        result.addProperty("rows", rt.size());
        return result;
    }

    public JsonObject getRoiManager() {
        RoiManager rm = RoiManager.getInstance();
        JsonObject result = new JsonObject();
        if (rm == null || rm.getCount() == 0) {
            result.addProperty("count", 0);
            result.add("rois", new JsonArray());
            return result;
        }

        Roi[] rois = rm.getRoisAsArray();
        result.addProperty("count", rois.length);
        JsonArray arr = new JsonArray();
        for (int i = 0; i < rois.length; i++) {
            JsonObject entry = new JsonObject();
            entry.addProperty("index", i);
            entry.addProperty("name", rm.getName(i));
            entry.addProperty("type", roiTypeName(rois[i].getType()));
            Rectangle bounds = rois[i].getBounds();
            JsonObject b = new JsonObject();
            b.addProperty("x", bounds.x);
            b.addProperty("y", bounds.y);
            b.addProperty("width", bounds.width);
            b.addProperty("height", bounds.height);
            entry.add("bounds", b);
            arr.add(entry);
        }
        result.add("rois", arr);
        return result;
    }

    /**
     * Snapshot the first {@code maxRows} rows and {@code maxCols} columns of
     * the current Results table as a JsonObject with "rows", "columns", and
     * "data" (array of row-arrays).  Returns null when the table is empty.
     * Used by ExecutionReporter to embed a results preview in the envelope.
     */
    /**
     * Snapshot the Results table, showing only rows from {@code startRow}
     * onwards (i.e. the rows added during the current execution).
     *
     * @param maxRows  maximum number of rows to include in the preview
     * @param maxCols  maximum number of columns to include
     * @param startRow first row to include (0-based); rows before this are
     *                 from a prior execution and are excluded from data[]
     */
    public static JsonObject snapshotResultsTable(int maxRows, int maxCols, int startRow) {
        ResultsTable rt = ResultsTable.getResultsTable();
        if (rt == null || rt.size() == 0) return null;

        int total = rt.size();
        int effectiveStart = Math.max(0, Math.min(startRow, total));
        int newRows = total - effectiveStart;
        if (newRows <= 0) return null;

        String[] allHeadings = rt.getHeadings();
        int cols = Math.min(allHeadings.length, maxCols);
        int rows = Math.min(newRows, maxRows);

        JsonArray columns = new JsonArray();
        for (int c = 0; c < cols; c++) columns.add(allHeadings[c]);

        JsonArray data = new JsonArray();
        for (int r = effectiveStart; r < effectiveStart + rows; r++) {
            JsonArray row = new JsonArray();
            for (int c = 0; c < cols; c++) {
                String sv = rt.getStringValue(allHeadings[c], r);
                if (sv != null && !sv.isEmpty()) {
                    row.add(sv);
                } else {
                    row.add(rt.getValueAsDouble(rt.getColumnIndex(allHeadings[c]), r));
                }
            }
            data.add(row);
        }

        JsonObject snapshot = new JsonObject();
        snapshot.addProperty("total_rows", total);
        snapshot.addProperty("new_rows", newRows);
        snapshot.add("columns", columns);
        snapshot.add("data", data);
        if (newRows > maxRows) {
            snapshot.addProperty("truncated", true);
        }
        if (allHeadings.length > maxCols) {
            snapshot.addProperty("truncated_columns", true);
            snapshot.addProperty("total_columns", allHeadings.length);
        }
        return snapshot;
    }

    /**
     * Returns the current Results table row count (0 if null/empty).
     */
    public static int resultsTableRowCount() {
        ResultsTable rt = ResultsTable.getResultsTable();
        return rt == null ? 0 : rt.size();
    }

    public JsonObject getLog(JsonObject params) {
        int count = params.has("count") ? params.get("count").getAsInt() : 50;
        count = Math.max(0, Math.min(count, 500));
        String logText = IJ.getLog();

        JsonArray lines = new JsonArray();
        if (logText != null && !logText.isEmpty()) {
            String[] allLines = logText.split("\n");
            int start = Math.max(0, allLines.length - count);
            for (int i = start; i < allLines.length; i++) {
                lines.add(allLines[i]);
            }
        }

        JsonObject result = new JsonObject();
        result.add("lines", lines);
        result.addProperty("total", lines.size());
        return result;
    }

    private ImagePlus findImageOrThrow(JsonObject params) {
        if (params.has("title")) {
            String title = params.get("title").getAsString();
            ImagePlus imp = WindowManager.getImage(title);
            if (imp == null) {
                throw new RuntimeException(
                        "Image not found: \"" + title + "\". " + availableTitlesHint());
            }
            return imp;
        }
        if (params.has("id")) {
            int id = params.get("id").getAsInt();
            ImagePlus imp = WindowManager.getImage(id);
            if (imp == null) {
                throw new RuntimeException(
                        "Image not found with id " + id + ". " + availableTitlesHint());
            }
            return imp;
        }
        ImagePlus imp = WindowManager.getCurrentImage();
        if (imp == null) {
            throw new RuntimeException("No active image. " + availableTitlesHint());
        }
        return imp;
    }

    private String availableTitlesHint() {
        int[] ids = WindowManager.getIDList();
        if (ids == null || ids.length == 0) {
            return "No images are open.";
        }
        StringBuilder sb = new StringBuilder("Open images: [");
        for (int i = 0; i < ids.length; i++) {
            ImagePlus img = WindowManager.getImage(ids[i]);
            if (i > 0) sb.append(", ");
            sb.append("\"").append(img != null ? img.getTitle() : "?").append("\"");
        }
        sb.append("]");
        return sb.toString();
    }

    private String typeName(int type) {
        switch (type) {
            case ImagePlus.GRAY8:      return "8-bit";
            case ImagePlus.GRAY16:     return "16-bit";
            case ImagePlus.GRAY32:     return "32-bit";
            case ImagePlus.COLOR_256:  return "8-bit color";
            case ImagePlus.COLOR_RGB:  return "RGB";
            default:                   return "unknown";
        }
    }

    private String roiTypeName(int type) {
        switch (type) {
            case Roi.RECTANGLE:    return "rectangle";
            case Roi.OVAL:         return "oval";
            case Roi.POLYGON:      return "polygon";
            case Roi.FREEROI:      return "freehand";
            case Roi.TRACED_ROI:   return "traced";
            case Roi.LINE:         return "line";
            case Roi.POLYLINE:     return "polyline";
            case Roi.FREELINE:     return "freeline";
            case Roi.ANGLE:        return "angle";
            case Roi.COMPOSITE:    return "composite";
            case Roi.POINT:        return "point";
            default:               return "unknown";
        }
    }
}


