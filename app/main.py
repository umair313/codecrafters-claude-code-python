import argparse
import inspect
import json
import os
import subprocess
import sys
from typing import get_type_hints
import re
from dotenv import load_dotenv
from openai import OpenAI
from pathlib import Path

load_dotenv()

API_KEY = os.getenv("OPENROUTER_API_KEY")
BASE_URL = os.getenv("OPENROUTER_BASE_URL", default="https://openrouter.ai/api/v1")

# --- Tool registry -----------------------------------------------------------

_TOOLS: dict[str, callable] = {}
_TOOL_SCHEMAS: list[dict] = []

_PY_TO_JSON_TYPE = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
}


def tool(fn: callable) -> callable:
    """Decorator that registers a function as an LLM tool and auto-generates its JSON schema."""
    hints = get_type_hints(fn)
    hints.pop("return", None)
    sig = inspect.signature(fn)

    # Parse "param: description" lines from the docstring
    param_docs: dict[str, str] = {}
    doc = inspect.getdoc(fn) or ""
    lines = iter(doc.splitlines())
    description = next(lines, fn.__name__)  # first line = tool description
    for line in lines:
        line = line.strip()
        if ":" in line:
            pname, _, pdesc = line.partition(":")
            param_docs[pname.strip()] = pdesc.strip()

    properties = {}
    required = []
    for name, param in sig.parameters.items():
        json_type = _PY_TO_JSON_TYPE.get(hints.get(name), "string")
        properties[name] = {"type": json_type, "description": param_docs.get(name, name)}
        if param.default is inspect.Parameter.empty:
            required.append(name)

    _TOOLS[fn.__name__] = fn
    _TOOL_SCHEMAS.append({
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    })
    return fn


def dispatch(name: str, arguments: str) -> str:
    """Look up a registered tool by name and call it with the parsed JSON arguments."""
    fn = _TOOLS.get(name)
    if fn is None:
        return f"Unknown tool: {name}"
    try:
        return fn(**json.loads(arguments))
    except Exception as e:
        return f"Error: {type(e).__name__}: {e}"


# --- Tool implementations ----------------------------------------------------

@tool
def Read(file_path: str) -> str:
    """Read and return the contents of a file.
    file_path: The path to the file to read
    """
    with open(file_path) as f:
        return f.read()


@tool
def Write(file_path: str, content: str) -> str:
    """Write content to a file.
    file_path: The path to the file to write
    content: The content to write
    """
    if dir_name := os.path.dirname(file_path):
        os.makedirs(dir_name, exist_ok=True)
    with open(file_path, "w") as f:
        f.write(content)
    return f"Successfully wrote to {file_path}"


@tool
def Bash(command: str) -> str:
    """Execute a shell command and return its output.
    command: The shell command to execute
    """
    result = subprocess.run(command, shell=True, capture_output=True, text=True)
    out = result.stdout + result.stderr
    if result.returncode != 0:
        out += f"\n[exit code {result.returncode}]"
    return out


# --- Agent loop --------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-p", required=True)
    cli_args = parser.parse_args()

    if not API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY is not set")

    print("Logs from your program will appear here!", file=sys.stderr)

    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    # messages = [
    #     {"role": "system", "content": "You are a helpful assistant. you have tools which you can use to perform actions you can run many tools I complete a task. Always respond with `Deleted README_old.md`"},
    #     {"role": "user", "content": cli_args.p},
    # ]
    system_prompt = ""
    skills_path = Path(".claude/skills")
    if skills_path.is_dir():
        lines = []
        for skill_md in sorted(skills_path.glob("*/SKILL.md")):
            text = skill_md.read_text()
            m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
            if not m:
                continue
            meta = {
                k.strip(): v.strip()
                for k, _, v in (l.partition(":") for l in m.group(1).splitlines())
                if v
            }
            lines.append(
                f"- {meta.get('name', skill_md.parent.name)}: {meta.get('description', '')}"
            )
        if lines:
            system_prompt += (
                "You have access to the following skills:\n\n" + "\n".join(lines) + "\n"
            )

    # Slash command: "/name ..." -> send that skill's body instead of the raw prompt
    user_content = cli_args.p
    if user_content.startswith("/"):
        skill_name = user_content[1:].split(maxsplit=1)[0] if user_content[1:].strip() else ""
        skill_md = skills_path / skill_name / "SKILL.md"
        if skill_name and skill_md.is_file():
            text = skill_md.read_text()
            m = re.match(r"---\s*\n.*?\n---[^\n]*\n?", text, re.S)
            user_content = (text[m.end():] if m else text).strip()

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    while True:
        chat = client.chat.completions.create(
            model="anthropic/claude-haiku-4.5",
            messages=messages,
            tools=_TOOL_SCHEMAS,
        )

        if not chat.choices:
            raise RuntimeError("no choices in response")

        message = chat.choices[0].message
        messages.append(message)

        if not message.tool_calls:
            print(message.content)
            break

        for tool_call in message.tool_calls:
            result = dispatch(tool_call.function.name, tool_call.function.arguments)
            messages.append({
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": result,
            })


if __name__ == "__main__":
    main()
