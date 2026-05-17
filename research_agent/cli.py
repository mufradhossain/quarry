"""CLI entrypoint for Research Agent v2.

Moved from agent.py so that the core agent module stays focused on
research logic, not argument parsing.
"""

import json

import httpx
from openai import OpenAI

from research_agent.config import ResearchConfig


def main():
    """CLI mode — runs the agent interactively or with a single prompt."""
    import argparse
    from research_agent.agent.agent import _coerce_args, _loosen_schemas
    from research_agent.agent.model_pool import ModelPool
    from research_agent.core.tool_executor import ToolExecutor

    config = ResearchConfig.from_env()

    parser = argparse.ArgumentParser(description="Research Agent v2")
    parser.add_argument("--model", "-m", default=None, help=f"Model name (default: {config.model})")
    parser.add_argument("--prompt", "-p", default=None, help="Run a single prompt and exit")
    parser.add_argument("--max-steps", type=int, default=config.max_steps, help="Max agent steps per query")
    args = parser.parse_args()

    # In CLI mode, use a simple synchronous wrapper
    from research_agent.tools import get_tools, execute as tool_execute

    model = args.model or config.model
    url = config.base_url
    key = config.api_key

    client_kwargs = {"base_url": url, "api_key": key}
    if "localhost" in url or "127.0.0.1" in url:
        client_kwargs["http_client"] = httpx.Client(verify=False)

    client = OpenAI(**client_kwargs)

    pool = ModelPool(client, [model], max_retries=config.api_retry_attempts, base_delay=config.api_retry_base_delay)
    executor = ToolExecutor(max_parallel=config.max_parallel_tools)

    system_prompt = (
        "You are a research assistant with access to many tools. "
        "Use them to find accurate, cited information. "
        "When researching, search multiple sources, cross-reference findings, "
        "and always cite your sources with URLs or DOIs. "
        "Provide thorough, well-structured answers."
    )

    tools = get_tools()
    api_tools = _loosen_schemas(tools) if tools else None

    print(f"Loaded {len(tools)} tools: {', '.join(t['function']['name'] for t in tools)}")
    print(f"Research Agent v2 | {url} | model: {model}")
    print("Type your message or 'quit' to exit.\n")

    def run_once(user_message: str) -> str:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]

        for step in range(args.max_steps):
            print(f"\n--- Step {step + 1} ---")

            try:
                response = client.chat.completions.create(
                    model=pool._next_model_sync(),
                    messages=messages,
                    tools=api_tools,
                    tool_choice="auto",
                    max_tokens=4096,
                )
            except Exception as e:
                error_msg = str(e)
                print(f"  API Error: {error_msg[:200]}")
                if "tool call validation" in error_msg:
                    messages.append({"role": "user", "content": "The previous tool call had a type error — try again with correct types."})
                    continue
                return f"API error: {error_msg}"

            choice = response.choices[0]
            msg = choice.message

            reasoning = getattr(msg, "reasoning", None)
            if reasoning:
                print(f"Reasoning: {reasoning[:300]}{'...' if len(reasoning) > 300 else ''}")

            if not msg.tool_calls:
                answer = msg.content or "(no response)"
                print(f"\nAgent: {answer}")
                return answer

            if msg.content:
                print(f"Thinking: {msg.content}")

            messages.append(msg)

            for tool_call in msg.tool_calls:
                fn_name = tool_call.function.name
                try:
                    fn_args = json.loads(tool_call.function.arguments)
                except json.JSONDecodeError:
                    fn_args = {}

                fn_args = _coerce_args(fn_name, fn_args, tools)

                print(f"  Tool: {fn_name}({json.dumps(fn_args)[:120]})")

                result = tool_execute(fn_name, fn_args, session_id="cli")

                display = result[:200] + "..." if len(result) > 200 else result
                print(f"  Result: {display}")

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": result[:8000],
                })

        print("\nAgent reached the maximum number of steps.")
        return ""

    if args.prompt:
        run_once(args.prompt)
        return

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not user_input or user_input.lower() in ("quit", "exit", "q"):
            print("Goodbye!")
            break

        run_once(user_input)


if __name__ == "__main__":
    main()
