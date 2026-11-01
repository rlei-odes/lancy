import os

# No outbound traffic at runtime: Haystack sends usage telemetry unless this is
# off, and it reads the variable when it is first imported.
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")
