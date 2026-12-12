import { app } from "../../scripts/app.js";
import { IMAGE_PRESETS } from "./image_prompt_presets.js";

const PRESET_WIDGET = "预设系统提示词";

function isLinked(node, name) {
    return node.inputs?.some((input) => input.name === name && input.link != null) ?? false;
}

function applyPreset(node, name) {
    const preset = IMAGE_PRESETS.get(name);
    if (!preset || isLinked(node, "system_prompt")) return;

    node.graph?.beforeChange?.();
    try {
        for (const [field, value] of Object.entries(preset)) {
            const widget = node.widgets.find((item) => item.name === field);
            if (!widget || isLinked(node, field) || widget.value === value) continue;
            widget.value = value;
            widget.callback?.(value);
        }
    } finally {
        node.graph?.afterChange?.();
        node.setDirtyCanvas(true, true);
    }
}

function addPresetWidget(node) {
    if (node.comfyClass !== "BasaltMediaToPrompt") return;

    const systemPrompt = node.widgets?.find((widget) => widget.name === "system_prompt");
    if (!systemPrompt) return;

    const existingPreset = node.widgets.find((widget) => widget.name === PRESET_WIDGET);
    if (existingPreset) {
        existingPreset.disabled = isLinked(node, "system_prompt");
        return;
    }

    // Keep the original widgets in order for workflows that store positional values.
    const presetWidget = node.addWidget("combo", PRESET_WIDGET, "", (name) => applyPreset(node, name), {
        values: ["", ...IMAGE_PRESETS.keys()],
        getOptionLabel: (value) => value || "不使用预设",
        serialize: false,
    });
    presetWidget.serialize = false;
    presetWidget.disabled = isLinked(node, "system_prompt");

    const onConnectionsChange = node.onConnectionsChange;
    node.onConnectionsChange = function (type, slot, connected, link, input) {
        const result = onConnectionsChange?.apply(this, arguments);
        if (input?.name === "system_prompt") {
            presetWidget.disabled = isLinked(this, "system_prompt");
            this.setDirtyCanvas(true, true);
        }
        return result;
    };
}

app.registerExtension({
    name: "comfyui_basalt_llm_node.system_prompt_presets",
    nodeCreated: addPresetWidget,
    loadedGraphNode(node) {
        if (node.comfyClass !== "BasaltMediaToPrompt") return;
        if (node.outputs?.length === 2) {
            // Keep existing links on the original prompt and server output slots.
            node.addOutput("positive_prompt", "STRING");
            node.addOutput("negative_prompt", "STRING");
        }
        addPresetWidget(node);
    },
});
