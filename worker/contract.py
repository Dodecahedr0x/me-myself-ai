"""The JSON each agent role must return. The instructions are in prompts/roles.py."""


# Provider schemas constrain generation. The app also validates proposals before use.
_TEXT = {"type": "string"}
_BOOL = {"type": "boolean"}


def _object(required, **properties):
    return {
        "type": "object",
        "properties": properties,
        "required": required.split(),
        "additionalProperties": False,
    }


def _array(items):
    return {"type": "array", "items": items}


_PROMISES = _array(_object("title due", title=_TEXT, due={"type": "number"}))
_SCHEMAS = {
    "suggestions": _object(
        "suggestions",
        suggestions=_array(
            _object(
                "title body reason project anchor evidence",
                title=_TEXT,
                body=_TEXT,
                reason=_TEXT,
                project=_TEXT,
                anchor=_TEXT,
                evidence=_array(_TEXT),
            )
        ),
    ),
    "task": _object(
        "outcome text kind commitments",
        outcome={"type": "string", "enum": ["done", "draft", "question", "skip", "run", "setup"]},
        text=_TEXT,
        kind=_TEXT,
        commitments=_PROMISES,
        style=_TEXT,
        files=_array(_object("path content old new", path=_TEXT, content=_TEXT, old=_TEXT, new=_TEXT)),
        calendar_event=_object(
            "title start end", title=_TEXT, start={"type": "number"}, end={"type": "number"}
        ),
        complete_after_send=_BOOL,
        next_step=_TEXT,
        independent_steps=_array(_object("title body", title=_TEXT, body=_TEXT)),
        read_files=_array(_TEXT),
        needs_platform={"type": "string", "enum": ["macos", "linux"]},
        unverified=_array(_TEXT),
        ask=_TEXT,
        summary=_TEXT,
        options=_array(_object("label detail recommended", label=_TEXT, detail=_TEXT, recommended=_BOOL)),
    ),
    "discovery": _object(
        "relevant title reason kind owned commitments",
        project=_TEXT,
        relevant=_BOOL,
        title=_TEXT,
        reason=_TEXT,
        kind=_TEXT,
        owned=_BOOL,
        deadline={"type": "number"},
        priority={"type": "string", "enum": ["urgent", "high", "medium", "low"]},
        commitments=_PROMISES,
        style=_TEXT,
    ),
    "review": _object("verdict summary changes", verdict={"type": "string", "enum": ["pass", "changes"]},
                      summary=_TEXT, changes=_array(_TEXT)),
    "decision": _object("question context choices", question=_TEXT, context=_TEXT,
                        choices=_array(_object("label detail recommended", label=_TEXT, detail=_TEXT, recommended=_BOOL)),
                        kind=_TEXT, answer=_TEXT, awaits_evidence=_BOOL),
    "improvement": _object("body reason", body=_TEXT, reason=_TEXT),
    "style": _object("body", body=_TEXT, question=_TEXT),
}
