#!/bin/sh
# Starts ComfyUI on the processor with these nodes and the API of fake_looptake.py, and runs run_comfyui.py.
# Usage: comfyui.sh FOLDER PORT. Needs uv and git. FOLDER keeps ComfyUI for the next run. The API gets PORT + 1.
set -eu
nodes=$(cd "$(dirname "$0")/.." && pwd)
folder=$1 port=$2 api=$(($2 + 1))
mkdir -p "$folder"
cd "$folder"
[ -d ComfyUI ] || git clone -q --depth 1 https://github.com/comfyanonymous/ComfyUI
[ -f installed ] || {
  uv venv -q --clear --python 3.12 .venv
  [ "$(uname)" = Darwin ] || uv pip install -q --python .venv torch torchvision --index-url https://download.pytorch.org/whl/cpu
  # The templates and the documents of ComfyUI are large, and the server runs without them.
  grep -v -e workflow-templates -e embedded-docs ComfyUI/requirements.txt >requirements.txt
  uv pip install -q --python .venv -r requirements.txt
  touch installed
}
ln -sfn "$nodes" ComfyUI/custom_nodes/looptake
rm -rf test-user && mkdir -p test-user/default
echo '{"looptake.apiKey": "lt_live_test"}' >test-user/default/comfy.settings.json
echo "http://127.0.0.1:$api" >test-user/looptake-server.txt
.venv/bin/python "$nodes/tests/fake_looptake.py" "$api" >fake.log 2>&1 &
fake=$!
.venv/bin/python ComfyUI/main.py --cpu --port "$port" --user-directory "$PWD/test-user" --disable-auto-launch >comfyui.log 2>&1 &
comfyui=$!
trap 'kill $fake $comfyui 2>/dev/null || true' EXIT
for _ in $(seq 300); do
  curl -s -m 2 "http://127.0.0.1:$port/system_stats" >/dev/null && break
  kill -0 $comfyui 2>/dev/null || break
  sleep 1
done
.venv/bin/python "$nodes/tests/run_comfyui.py" "http://127.0.0.1:$port" || { tail -40 comfyui.log fake.log; exit 1; }
