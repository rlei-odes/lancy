"""The API's OpenAPI schema as JSON on stdout, for the frontend's generated
types (frontend/openapi.json → src/lib/api-schema.d.ts; CI checks both are
current).

    python -m lancy.openapi > ../frontend/openapi.json
"""

import json
import sys

from lancy.api import app

if __name__ == "__main__":
    json.dump(app.openapi(), sys.stdout, indent=1, ensure_ascii=False, sort_keys=True)
    sys.stdout.write("\n")
