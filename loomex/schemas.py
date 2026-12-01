"""JSON Schema definitions and validation helpers for loomex configuration files."""

from jsonschema import Draft202012Validator, ValidationError

from .errors import LoomexError

_NONEMPTY_STR = {"type": "string", "minLength": 1}
_UNIQUE_NAMES = {"type": "array", "items": _NONEMPTY_STR, "uniqueItems": True}
_VARS_SECTION = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "required": _UNIQUE_NAMES,
        "vars": {
            "type": "object",
            "propertyNames": _NONEMPTY_STR,
            "additionalProperties": {"type": "object"},
        },
    },
}

PROJECT_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "paths": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "root": _NONEMPTY_STR,
                "projects": _UNIQUE_NAMES,
                "meta": {**_UNIQUE_NAMES, "minItems": 1},
                "flows": {**_UNIQUE_NAMES, "minItems": 1},
                "agents": {**_UNIQUE_NAMES, "minItems": 1},
            },
        },
        "defaults": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "agent": _NONEMPTY_STR,
                "system": _NONEMPTY_STR,
                "input_file": _NONEMPTY_STR,
            },
        },
    },
}

META_SCHEMA = {
    "type": "object",
    "required": ["agent"],
    "additionalProperties": True,
    "properties": {
        "agent": {
            "type": "object",
            "required": ["id"],
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string", "pattern": r"^[A-Za-z0-9_][\w.-]*$"},
                "version": {"type": "string"},
                "description": {"type": "string"},
                "role": {"type": "string"},
            },
        },
        "bindings": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "flow": _NONEMPTY_STR,
                "entry_step": _NONEMPTY_STR,
                "steps": {
                    "type": "object",
                    "propertyNames": _NONEMPTY_STR,
                    "additionalProperties": _NONEMPTY_STR,
                },
            },
        },
        "security": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "allowed_sub_agents": _UNIQUE_NAMES,
                "allowed_mcp_tools": _UNIQUE_NAMES,
            },
        },
        "context": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "required": _UNIQUE_NAMES,
                "optional": _UNIQUE_NAMES,
            },
        },
        "params": {"type": "object"},
        "input": _VARS_SECTION,
        "output": _VARS_SECTION,
        "schemas": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "input": {},
                "output": {},
            },
        },
    },
}

_MODEL_SPEC = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "url": _NONEMPTY_STR,
        "model": _NONEMPTY_STR,
        "api_key_env": _NONEMPTY_STR,
    },
}

_ALLOW_DENY_PAIR = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "children": _UNIQUE_NAMES,
        "tools": _UNIQUE_NAMES,
    },
}

_ALLOW_DENY_BLOCK = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "allow": _ALLOW_DENY_PAIR,
        "deny": _ALLOW_DENY_PAIR,
    },
}

SECURITY_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "default_policy": {"type": "string", "enum": ["allow", "deny"]},
        "global": _ALLOW_DENY_BLOCK,
        "agents": {
            "type": "object",
            "propertyNames": _NONEMPTY_STR,
            "additionalProperties": _ALLOW_DENY_BLOCK,
        },
    },
}

SYSTEM_SCHEMA = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "max_calls": {"type": "integer", "minimum": 1},
        "max_call_depth": {"type": "integer", "minimum": 0},
        "security_file": _NONEMPTY_STR,
        "security": SECURITY_SCHEMA,
        "embedding": {
            "type": "object",
            "additionalProperties": False,
            "required": ["provider"],
            "properties": {
                "provider": {"type": "string", "enum": ["http", "script"]},
                "model": _NONEMPTY_STR,
                "url": _NONEMPTY_STR,
                "api_key_env": _NONEMPTY_STR,
                "script": _NONEMPTY_STR,
            },
        },
        "retrieval": {
            "type": "object",
            "additionalProperties": False,
            "required": ["provider"],
            "properties": {
                "provider": {"type": "string", "enum": ["sqlite_fts", "sqlite_hybrid", "llamaindex", "script"]},
                "db_path": _NONEMPTY_STR,
                "script": _NONEMPTY_STR,
                "default_namespace": _NONEMPTY_STR,
                "data_dir": _NONEMPTY_STR,
                "chunk_size": {"type": "integer", "minimum": 50},
                "chunk_overlap": {"type": "integer", "minimum": 0},
                "chunker": _NONEMPTY_STR,
            },
        },
        "mcp": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "servers": {
                    "type": "object",
                    "propertyNames": _NONEMPTY_STR,
                    "additionalProperties": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["transport"],
                        "properties": {
                            "transport": {"type": "string", "enum": ["stdio", "http"]},
                            "command": _NONEMPTY_STR,
                            "args": {"type": "array", "items": {"type": "string"}},
                            "url": _NONEMPTY_STR,
                            "env": {"type": "object", "additionalProperties": {"type": "string"}},
                            "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                            "timeout": {"type": "number", "minimum": 1},
                        },
                    },
                },
            },
        },
        "model_mode": {"type": "string", "enum": ["live", "mock"]},
        "replay_file": _NONEMPTY_STR,
        "active_models": _UNIQUE_NAMES,
        "models": {
            "type": "object",
            "propertyNames": _NONEMPTY_STR,
            "additionalProperties": _MODEL_SPEC,
        },
        "users": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "additionalProperties": True,
                "properties": {
                    "active": {"type": ["string", "null"]},
                    "grants": _UNIQUE_NAMES,
                    "items": {"type": "array", "items": {"type": "object"}},
                },
            },
        },
    },
}


def validate_config(data, schema, code="invalid_project"):
    """Validate a decoded config mapping against its JSON Schema while allowing user extensions."""
    try:
        Draft202012Validator(schema).validate(data)
    except ValidationError as exc:
        path = ".".join(str(p) for p in exc.absolute_path)
        detail = f"{path}: {exc.message}" if path else exc.message
        raise LoomexError(code, detail) from exc
    return data
