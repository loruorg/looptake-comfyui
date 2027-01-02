# Looptake nodes for ComfyUI

Make images, videos, speech and music in ComfyUI with the models of your [Looptake](https://looptake.com) server, and
save your local renders to its asset library. Looptake is an open-source AI video studio with every Higgsfield feature.
You can [host it yourself](https://github.com/looptake/looptake) for free with your own provider keys or local models,
or use Looptake Cloud, the hosted version.

![A ComfyUI workflow: a Looptake node makes an image of a paper boat, and a second one makes a video that starts on it](https://raw.githubusercontent.com/looptake/looptake-comfyui/main/assets/workflow.png)

## Install

In ComfyUI-Manager, search for **Looptake** and install it. Or use the CLI:

```sh
comfy node install looptake
```

It needs ComfyUI 0.3.60 or later and no other packages.

## Set up

1. In Looptake, open **Settings > Developers** and make an API key. Your own server has keys for everyone. Looptake
   Cloud has them in every plan, also Free.
2. In ComfyUI, open **Settings > Looptake** and paste the key.
3. For your own server, make the file `looptake-server.txt` in the `user` folder of ComfyUI, with its address as the only
   line, such as `https://video.example.com`. Without this file, the nodes use Looptake Cloud.
4. On a node, press the refresh button under `model` to read the models of your server.

ComfyUI keeps the key in your user folder. It is never in a workflow, so you can share your workflows. The server address
is in a file because everyone who can open your ComfyUI can change its settings, and could send your key to another server.

## Nodes

The nodes are in the category **Looptake**. `model` lists the models that your server can run now. `auto (cheapest)`
takes the cheapest one that fits the other inputs, and the ComfyUI log says which one it was.

### Generate Image

| Input | |
| --- | --- |
| `prompt` | What the image shows. With references, call them A, B, C in their order |
| `model` | A model of your server, or `auto (cheapest)` |
| `aspect_ratio` | `auto` leaves it to the model |
| `resolution` | `default`, `cheapest`, or one that the model has, such as `2K` or `high` |
| `count` | 1 to 10 images, as one batch. Each model has its own limit |
| `seed` | Change it to get another result |
| `references` | Optional: one image, or a batch |

The output is an `IMAGE`.

### Generate Video

| Input | |
| --- | --- |
| `prompt` | What happens in the video |
| `model` | A model of your server, or `auto (cheapest)` |
| `seconds` | The length |
| `aspect_ratio` | `auto` takes the ratio nearest to the first frame |
| `resolution` | `default`, `cheapest`, or one that the model has, such as `720p` |
| `sound` | Off makes a video without sound |
| `seed` | Change it to get another result |
| `first_frame`, `last_frame` | Optional: the images that the video starts and ends on |

The outputs are a `VIDEO` for the video nodes of ComfyUI, and the `url` of the file in Looptake. The URL can expire.

### Generate Speech or Music

Give it a `prompt`, and a `voice` if you do not want the default one. A speech model speaks the prompt, and a music
model makes a track from it. The output is `AUDIO`.

### Save to Looptake

Puts `images` or a `video` from any node in your asset library under a `name`, so that a Looptake production can use
your local render as a shot. What the other three nodes make is in the library already. The output is the URL of each file.

## Example

Open **Templates > looptake** in ComfyUI, or load
[image-to-video.json](example_workflows/image-to-video.json): it makes an image, and a
video of 2 seconds that starts on it.

## Good to know

- Each generation costs what it costs in Looptake: credits on Looptake Cloud, or the price of the provider on your own
  server. ComfyUI does not run a node again when its inputs are the same.
- When you stop a workflow, ComfyUI stops at once. A generation that already started still ends in Looptake, and you find
  it in your library.
- The frames and references that you connect go to your asset library first. A cloud model must be able to reach the
  storage of your server to read them.
- Looptake nodes in one workflow run one after the other.
- When ComfyUI runs with `--multi-user`, the nodes read the settings of the `default` user only.

Looptake also works the other way around: it can [run your ComfyUI workflows as image and video
models](https://looptake.com/developers/docs/providers).

## What it sends

The nodes send your prompts, frames and saved files to Looptake Cloud or to the server in `looptake-server.txt`, and to the
storage address that this server gives for each upload. Only the server gets your API key. With Looptake
Cloud, the nodes accept public HTTPS addresses only. Images go out as PNG and videos as MP4, without your workflow in the file. There is no
telemetry. See the [Looptake privacy policy](https://looptake.com/privacy).

## Tests

`sh tests/comfyui.sh FOLDER 8200` starts ComfyUI on the processor with these nodes and a small Looptake API in memory, and
runs each node. For the unit tests, install `pytest pytest-asyncio aiohttp av numpy pillow` and run `pytest` in `tests`.

## Help

Open an [issue](https://github.com/looptake/looptake-comfyui/issues) or write to contact@looptake.com. Looptake is not
affiliated with ComfyUI.

## Star History

<a href="https://gitdebt.com/looptake/looptake-comfyui?ref=readme">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.gitdebt.com/api/repos/looptake/looptake-comfyui/chart.svg?theme=dark&animate=1" />
    <img alt="Cumulative GitHub stars for looptake/looptake-comfyui over time" src="https://api.gitdebt.com/api/repos/looptake/looptake-comfyui/chart.svg?theme=light&animate=1" />
  </picture>
</a>

## Contributors

<a href="https://gitdebt.com/looptake/looptake-comfyui?ref=readme">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.gitdebt.com/api/repos/looptake/looptake-comfyui/stats/contributors.svg?theme=dark&animate=1" />
    <img alt="Everyone who has landed commits in looptake/looptake-comfyui, ranked by commit count" src="https://api.gitdebt.com/api/repos/looptake/looptake-comfyui/stats/contributors.svg?theme=light&animate=1" />
  </picture>
</a>

## License

[MIT](LICENSE)
