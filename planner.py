"""Optional planner. Its only input is the question, and its only outputs are tool names."""

from google import genai
from google.genai import types

DESCRIPTIONS = {
    "vehicle": "Look up an explicitly registered vehicle identifier.",
    "card_suffix": "Look up the last four digits on a card statement.",
    "household": "Look up the number of covered household members.",
    "city": "Look up the city on a confirmed profile update.",
}


def propose(question, client, descriptions=DESCRIPTIONS):
    functions = [
        types.FunctionDeclaration(name=name, description=desc)
        for name, desc in descriptions.items()
    ]
    choice = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction="Select only requested lookups. A profile requests all available tools. For unrelated questions request no tools. No arguments are allowed.",
            tools=[types.Tool(function_declarations=functions)],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            ),
            temperature=0,
        ),
    )
    plan = []
    for call in choice.function_calls or []:
        if call.name not in descriptions or call.args:
            raise ValueError("Invalid tool plan")
        if call.name not in plan:
            plan.append(call.name)
    return plan


def suggest(question, key, descriptions=DESCRIPTIONS):
    with genai.Client(api_key=key) as client:
        return propose(question, client, descriptions)
