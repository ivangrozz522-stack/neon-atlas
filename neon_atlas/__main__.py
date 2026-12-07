import argparse
import json
import os
import sys

from .model import DEEPSEEK_URL, ChatModel
from .session import AtlasError, Session


def window_handle(value):
    base = 16 if value.lower().startswith("0x") else 10
    number = int(value, base)
    if not 0 < number < 2 ** 64:
        raise argparse.ArgumentTypeError("expected a positive Windows window handle")
    return number


def parser():
    root = argparse.ArgumentParser(description="Window-scoped desktop tools for AI assistants.")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("windows", help="list visible Windows windows and their handles")
    snapshot = commands.add_parser("snapshot", help="show accessible controls in a window")
    snapshot.add_argument("--window", type=window_handle, required=True)
    mcp = commands.add_parser("mcp", help="serve desktop tools over local MCP stdio")
    mcp.add_argument("--window", type=window_handle, default=os.environ.get("NEON_ATLAS_WINDOW"),
                     help="selected handle (or set NEON_ATLAS_WINDOW)")
    mcp.add_argument("--images", action="store_true", help="allow client-requested PNG window images")
    run = commands.add_parser("run", help="connect a model API directly")
    run.add_argument("--window", type=window_handle, required=True)
    run.add_argument("--base-url", default=DEEPSEEK_URL, help="OpenAI-compatible API base URL")
    run.add_argument("--model", default=None, help="API model ID (DeepSeek default: deepseek-flash)")
    run.add_argument("--key-env", help="name of the environment variable holding the API key")
    run.add_argument("--json-mode", action=argparse.BooleanOptionalAction, default=None)
    run.add_argument("--vision", action="store_true", help="send window images to the configured model API")
    run.add_argument("--preview", action="store_true", help="print one proposal without executing it")
    run.add_argument("--max-steps", type=int, choices=range(1, 21), default=8, metavar="1-20")
    run.add_argument("task")
    return root


def run_agent(args, session):
    deepseek = args.base_url.rstrip("/") == DEEPSEEK_URL
    model_name = args.model or ("deepseek-flash" if deepseek else None)
    if not model_name:
        raise AtlasError("Supply --model when using a custom API.")
    key_env = args.key_env or ("DEEPSEEK_API_KEY" if deepseek else None)
    key = os.environ.get(key_env) if key_env else None
    if key_env and not key:
        raise AtlasError(f"Set the {key_env} environment variable first.")
    json_mode = deepseek if args.json_mode is None else args.json_mode
    model = ChatModel(args.base_url, model_name, key, json_mode=json_mode)
    history = []
    for step in range(1, args.max_steps + 1):
        observation, image = session.observe(args.vision)
        action = model.propose(args.task, observation, image, history)
        if args.preview:
            print(json.dumps(action.__dict__, ensure_ascii=False))
            return 0
        if action.kind == "finish":
            print(action.text)
            return 0
        session.perform(observation["snapshot"], action)
        history.append(action.kind)
        print(f"Step {step}: {action.kind} completed.", flush=True)
    print("Step limit reached. Check the selected window before continuing.", file=sys.stderr)
    return 1


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "mcp":
            if args.window is None:
                raise AtlasError("Select a window with --window or NEON_ATLAS_WINDOW.")
            from .server import serve

            try:
                serve(args.window, args.images)
            except ModuleNotFoundError as error:
                if error.name != "mcp":
                    raise
                raise AtlasError("Install the MCP extra with: python -m pip install .[mcp]") from error
            return 0

        from .windows import WindowsDesktop, available_windows

        if args.command == "windows":
            for handle, title in available_windows():
                print(f"{handle:#x}  {title}")
            return 0
        if args.command == "snapshot":
            result, _ = Session(WindowsDesktop(args.window)).observe()
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        return run_agent(args, Session(WindowsDesktop(args.window), allow_images=args.vision))
    except AtlasError as error:
        print(f"neon-atlas: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
