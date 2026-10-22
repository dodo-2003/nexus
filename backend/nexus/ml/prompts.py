"""Chat-template helpers shared by backends, the synthetic engine and the dispatcher.

What this file does: builds the system prompt for a task from its spec (so every module
phrases the task the same way), converts examples into chat-format JSONL records, and renders
messages into a plain-text ChatML prompt for backends without a tokenizer template (mock).
Proposal: M2 (spec), M3 (teacher prompts), M4 (training records), M6 (serving prompts).
Connects: ``m3_synthetic``, ``m4_training`` and ``m6_dispatcher`` import these; the mock backend
uses ``render_chatml`` to count prompt tokens.
"""

from __future__ import annotations

import json
from typing import Any

from nexus.ml.backends.base import ChatMessage


def task_system_prompt(
    name: str,
    task_type: str,
    description: str = "",
    output_schema: dict[str, Any] | None = None,
    spec: dict[str, Any] | None = None,
) -> str:
    """Compose the system prompt that tells the model exactly what the specialist does.

    Args:
        name: Task name ("support-ticket-classifier").
        task_type: classify / extract / rewrite / generate.
        description: One or two sentences from the questionnaire.
        output_schema: ``{"labels": [...]}`` for classify, ``{"fields": [...]}`` for extract.
        spec: The compiled Blueprint spec (tone, format, edge cases) if any.

    Returns:
        The system prompt string.
    """
    output_schema = output_schema or {}
    spec = spec or {}
    lines = [f"You are {name}, a specialist assistant."]
    if description:
        lines.append(description.strip())
    if task_type == "classify" and output_schema.get("labels"):
        labels = ", ".join(str(label) for label in output_schema["labels"])
        lines.append(f"Classify the input into exactly one of these categories: {labels}.")
        lines.append("Reply with the category name only.")
    elif task_type == "extract" and output_schema.get("fields"):
        fields = ", ".join(str(f) for f in output_schema["fields"])
        lines.append(f"Extract these fields from the input as a JSON object: {fields}.")
        lines.append("Reply with the JSON object only.")
    elif task_type == "rewrite":
        lines.append("Rewrite the input as instructed. Reply with the rewritten text only.")
    else:
        lines.append("Produce the requested output. Reply with the output only.")
    if spec.get("tone"):
        lines.append(f"Tone: {spec['tone']}.")
    if spec.get("format_rules"):
        lines.append(f"Format rules: {spec['format_rules']}")
    return "\n".join(lines)


def example_to_record(system: str, user: str, assistant: str) -> dict[str, Any]:
    """Return one chat-format JSONL record (what mlx-lm and our torch loop both read)."""
    return {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ]
    }


def record_to_messages(record: dict[str, Any]) -> list[ChatMessage]:
    """Parse a JSONL record back into ``ChatMessage`` objects."""
    return [ChatMessage(role=m["role"], content=m["content"]) for m in record["messages"]]


def render_chatml(messages: list[ChatMessage], add_generation_prompt: bool = True) -> str:
    """Render messages in ChatML (the template Qwen2.5 and SmolLM2 use).

    Args:
        messages: The conversation.
        add_generation_prompt: Append the assistant header so the model continues from it.

    Returns:
        A prompt string.
    """
    parts = [f"<|im_start|>{m.role}\n{m.content}<|im_end|>" for m in messages]
    if add_generation_prompt:
        parts.append("<|im_start|>assistant\n")
    return "\n".join(parts)


def dumps_record(record: dict[str, Any]) -> str:
    """Serialise one record as a single JSONL line."""
    return json.dumps(record, ensure_ascii=False)
