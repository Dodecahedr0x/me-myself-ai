"""Size, count and time limits of a prepared task."""

AGENT_TIMEOUT = 180
MAX_INPUT = 256 * 1024
MAX_OUTPUT = 256 * 1024
MAX_FILE = 24 * 1024
MAX_CONTEXT = 72 * 1024
# Explicit requests may use more of the worker's bounded input for a single source file.
MAX_NAMED_FILE = 104 * 1024
MAX_NAMED_CONTEXT = 136 * 1024
MAX_FILES = 24
MAX_EDITS = 12
# An existing file too large for context can still take exact-text replacements.
MAX_EDIT_FILE = 1024 * 1024
# Saved changes accumulate across attempts and hold full resulting text.
MAX_SAVED_EDITS = 100
MAX_SAVED_CONTEXT = 4 * 1024 * 1024
