import json


def run_agent(openai_client, agent_name, user_input, handlers, max_turns=10):
    """Run one Foundry agent to completion, executing its function calls locally.
    Returns (final_text, trace)."""
    ref = {"agent_reference": {"name": agent_name, "type": "agent_reference"}}
    resp = openai_client.responses.create(input=user_input, extra_body=ref)
    trace = []
    for _ in range(max_turns):
        calls = [o for o in resp.output if o.type == "function_call"]
        if not calls:
            return resp.output_text, trace
        outputs = []
        for c in calls:
            args = json.loads(c.arguments or "{}")
            try:
                result = handlers[c.name](**args)
            except Exception as e:  # return errors to the agent instead of crashing
                result = {"error": f"{type(e).__name__}: {e}"}
            trace.append({"tool": c.name, "args": args})
            outputs.append({"type": "function_call_output", "call_id": c.call_id,
                            "output": json.dumps(result, default=str)})
        resp = openai_client.responses.create(input=outputs, previous_response_id=resp.id, extra_body=ref)
    raise RuntimeError(f"{agent_name}: exceeded {max_turns} turns")