import os

# No outbound traffic at runtime: Haystack sends usage telemetry unless this is
# off, and it reads the variable when it is first imported.
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")
# Nor code from elsewhere: transformers (Docling's layout model) otherwise
# fetches compiled kernels from the Hugging Face Hub for the layers it has one for.
os.environ.setdefault("USE_HUB_KERNELS", "NO")
