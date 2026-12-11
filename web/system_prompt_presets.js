import { app } from "../../scripts/app.js";

const PRESET_WIDGET = "预设系统提示词";
const PRESETS = new Map([
    [
        "Z-Image",
        "用自然语言描述画面。先写主体的外观、姿态和画面位置，再写场景层次、视角、光线方向、色彩和可见材质。" +
        "准确保留素材的摄影或绘画风格。把可辨认的画内文字按原样放在双引号中。",
    ],
    [
        "Flux",
        "用连贯的自然语言先写主体与动作，再写表现媒介、场景和光线。" +
        "明确多个主体各自的属性与空间关系，用具体的构图、焦点和材质描述画面。" +
        "需要呈现的文字用双引号保留原样，并交代位置。",
    ],
    [
        "Krea2",
        "用自然语言描述主体与构图，重点刻画素材的视觉风格。" +
        "用具体的色板、光影反差、材质、笔触或颗粒感体现艺术方向，保留画面的氛围与表现媒介。",
    ],
    [
        "Moss",
        "用一段自然语言描述整体画面与局部布局，交代主要元素的相对位置、大小、对齐与层级。" +
        "遇到海报、标识或多栏版式时，分别描述各区域，并保留可辨认文字的原文、位置与字形。",
    ],
    [
        "QwenImage2.1",
        "写一段连贯而具体的画面描述，交代主体、背景、构图和风格。" +
        "用双引号逐字保留可辨认的画内文字及其原语言，并写明每段文字的位置、大小、颜色和排列方式。",
    ],
    [
        "Anima",
        "用半角逗号分隔单行标签。英文输出使用 Danbooru 风格标签，中文输出使用相应的简短中文标签。" +
        "按角色数量、外观、服饰、表情与动作、取景、背景、光照和画风排列，选用符合素材可见内容的标签。",
    ],
    [
        "minimaxH3",
        "按时间顺序写视频提示词，交代初始画面、主体动作、镜头运动和结束状态。" +
        "视频素材保留可观察到的动作节奏与镜头变化。静态素材以画面为首帧，写出与场景相符的连贯运动。" +
        "声音与台词以素材或用户明确给出的信息为依据。",
    ],
]);

function systemPromptIsLinked(node) {
    return node.inputs?.some(({ name, link }) => name === "system_prompt" && link != null) ?? false;
}

function addPresetWidget(node) {
    if (node.comfyClass !== "BasaltMediaToPrompt") return;

    const systemPrompt = node.widgets?.find((widget) => widget.name === "system_prompt");
    if (!systemPrompt) return;

    const existingPreset = node.widgets.find((widget) => widget.name === PRESET_WIDGET);
    if (existingPreset) {
        existingPreset.disabled = systemPromptIsLinked(node);
        return;
    }

    // Keep the original widgets in order for workflows that store positional values.
    const presetWidget = node.addWidget("combo", PRESET_WIDGET, "", (name) => {
        const instructions = PRESETS.get(name);
        if (!instructions || systemPromptIsLinked(node)) return;

        const text = `根据输入素材，为 ${name} 反推一条可直接使用的生成提示词。${instructions}只输出提示词正文。`;
        node.graph?.beforeChange?.();
        systemPrompt.value = text;
        node.graph?.afterChange?.();
        node.setDirtyCanvas(true, true);
    }, {
        values: ["", ...PRESETS.keys()],
        getOptionLabel: (value) => value || "不使用预设",
        serialize: false,
    });
    presetWidget.serialize = false;
    presetWidget.disabled = systemPromptIsLinked(node);

    const onConnectionsChange = node.onConnectionsChange;
    node.onConnectionsChange = function (type, slot, connected, link, input) {
        const result = onConnectionsChange?.apply(this, arguments);
        if (input?.name === "system_prompt") {
            presetWidget.disabled = systemPromptIsLinked(this);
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
