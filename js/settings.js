import { app } from "../../scripts/app.js";

app.registerExtension({
  name: "looptake.settings",
  settings: [
    {
      id: "looptake.apiKey",
      category: ["Looptake", "Connection", "API key"],
      name: "API key",
      tooltip:
        "In Looptake, open Settings, Developers and make a key. ComfyUI keeps it in your user folder and never in a workflow.",
      type: "text",
      attrs: { type: "password", autocomplete: "off" },
      defaultValue: "",
    },
    {
      id: "looptake.server",
      category: ["Looptake", "Connection", "Server address"],
      name: "Server address",
      tooltip: "Your own Looptake server, such as https://video.example.com, or Looptake Cloud: https://looptake.com",
      type: "text",
      defaultValue: "https://looptake.com",
    },
  ],
});
