import { app } from "../../scripts/app.js";

const START_NODE = "BasaltStart";
const TOGGLE_PREFIX = "enable_";
const initialized = new WeakSet();

function updateFields(node) {
    const widgets = new Map((node.widgets ?? []).map((widget) => [widget.name, widget]));
    const configMode = widgets.get("source")?.value === "config";

    function show(name, visible) {
        const widget = widgets.get(name);
        if (widget) widget.hidden = !visible;
    }

    show("model_path", !configMode);
    show("config_path", configMode);
    show("model_alias", configMode);

    for (const [name, widget] of widgets) {
        if (name.startsWith(TOGGLE_PREFIX)) {
            show(name.slice(TOGGLE_PREFIX.length), widget.value === true);
        }
    }

    const size = node.computeSize();
    node.setSize([Math.max(node.size[0], size[0]), size[1]]);
    node.setDirtyCanvas(true, true);
}

function setup(node) {
    if (node.comfyClass !== START_NODE || initialized.has(node)) return;
    initialized.add(node);
    for (const widget of node.widgets ?? []) {
        if (widget.name === "source" || widget.name.startsWith(TOGGLE_PREFIX)) {
            const previous = widget.callback;
            widget.callback = function (...args) {
                const result = previous?.apply(this, args);
                updateFields(node);
                return result;
            };
        }
    }
    updateFields(node);
}

app.registerExtension({
    name: "comfyui_basalt_llm_node.start_options",
    nodeCreated(node) {
        setup(node);
    },
    loadedGraphNode(node) {
        if (node.comfyClass !== START_NODE) return;
        setup(node);
        updateFields(node);
    },
});
