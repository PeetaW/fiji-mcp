import javax.script.ScriptEngine;
import javax.script.ScriptEngineManager;

// Run in Java source-file mode on the dedicated Fiji classpath, without starting the UI.
public class CheckJavaScript {
    public static void main(String[] args) throws Exception {
        ScriptEngineManager manager = new ScriptEngineManager();
        ScriptEngine engine = manager.getEngineByName("javascript");
        if (engine == null) {
            // Reserve this exit status for a missing provider. JVM errors must stop setup.
            System.exit(3);
        }
        Object value = engine.eval("6 * 7");
        if (!(value instanceof Number) || ((Number) value).doubleValue() != 42) {
            throw new IllegalStateException("JavaScript engine failed the arithmetic check");
        }
        System.out.println("Fiji JavaScript engine: " + engine.getFactory().getEngineName());
    }
}
